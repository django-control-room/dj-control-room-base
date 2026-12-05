import functools
from typing import Optional

from django.conf import settings as django_settings
from django.contrib import admin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest
from django.templatetags.static import static
from django.urls import reverse
from django.utils.html import format_html, mark_safe
from django.utils.module_loading import import_string

from dj_control_room_base.core.panel_tool import PanelTool


# Default keys merged before panel ``defaults`` (see ``get_settings``). Panels omit
# these in ``conf.py`` and still get consistent behaviour across CSS, permission and
# admin site handling. ``ADMIN_SITE`` is a dotted import path to the ``AdminSite``
# instance a panel registers on and renders against (see ``get_admin_site``).
PANEL_BUILTIN_DEFAULTS: dict[str, object] = {
    "LOAD_DEFAULT_CSS": True,
    "EXTRA_CSS": [],
    "THEME_AUTO_DETECT": True,
    "ALLOWED_GROUPS": [],
    "REQUIRE_SUPERUSER": False,
    "SCOPE_PERMISSIONS": {},
    "ADMIN_SITE": "django.contrib.admin.site",
}

# INSTALLED_APPS label -> static path under dj_control_room_base.
# Detection walks INSTALLED_APPS in order and picks the first match.
THEME_ADAPTER_PATHS: dict[str, str] = {
    "unfold": "dj_control_room_base/css/themes/unfold.css",
    "jazzmin": "dj_control_room_base/css/themes/jazzmin.css",
    "grappelli": "dj_control_room_base/css/themes/grappelli.css",
    "admin_interface": "dj_control_room_base/css/themes/admin-interface.css",
    "django_admin_dracula": "dj_control_room_base/css/themes/dracula.css",
}

# General light/dark pin stylesheets for known third-party skins without a
# first-class adapter. Pin design-system tokens so OS/browser color-scheme
# preferences cannot clash with a light or dark host admin.
THEME_GENERAL_LIGHT_PATH: str = "dj_control_room_base/css/themes/general-light.css"
THEME_GENERAL_DARK_PATH: str = "dj_control_room_base/css/themes/general-dark.css"

# INSTALLED_APPS labels for skins we recognize but do not ship a palette
# remap for. First match in INSTALLED_APPS wins over later entries; a
# supported adapter label always wins when it appears first.
THEME_GENERAL_LIGHT_APPS: frozenset[str] = frozenset(
    {
        "simpleui",
        "semantic_admin",
        "django_admin_kubi",
        "django_daisy",
        "jet",
        "djangocms_admin_style",
        "bootstrap_admin",
    }
)
THEME_GENERAL_DARK_APPS: frozenset[str] = frozenset({})


def detect_theme_adapter_path(
    installed_apps: Optional[list] = None,
) -> Optional[str]:
    """Return a theme stylesheet path for the first known skin in ``INSTALLED_APPS``.

    Walks ``INSTALLED_APPS`` in order and returns:

    - a first-class adapter path from :data:`THEME_ADAPTER_PATHS`, or
    - :data:`THEME_GENERAL_LIGHT_PATH` / :data:`THEME_GENERAL_DARK_PATH`
      when a known unsupported skin from
      :data:`THEME_GENERAL_LIGHT_APPS` / :data:`THEME_GENERAL_DARK_APPS`
      is found first, or
    - ``None`` for stock Django admin (no theme app).

    ``installed_apps`` may be passed explicitly (useful in tests); otherwise
    ``django.conf.settings.INSTALLED_APPS`` is used.
    """
    apps = (
        list(installed_apps)
        if installed_apps is not None
        else list(django_settings.INSTALLED_APPS)
    )
    for app in apps:
        # Support both "unfold" and "unfold.apps.UnfoldConfig"-style entries.
        label = app.split(".", 1)[0] if isinstance(app, str) else ""
        path = THEME_ADAPTER_PATHS.get(label)
        if path is not None:
            return path
        if label in THEME_GENERAL_LIGHT_APPS:
            return THEME_GENERAL_LIGHT_PATH
        if label in THEME_GENERAL_DARK_APPS:
            return THEME_GENERAL_DARK_PATH
    return None


class PanelConfig:
    """
    Binds a panel's settings key and defaults into a single reusable object.

    Instantiate once in the panel's conf.py, then use the instance methods
    in views and elsewhere - no need to pass settings_key or defaults at
    every call site.

    Builtin defaults (:data:`PANEL_BUILTIN_DEFAULTS`) are merged beneath
    the panel ``defaults``, then hub overrides and project Django settings.

    Permission checks use the same merged mapping as ``get_settings()`` on each call.

    Example::

        # myapp/conf.py
        from dj_control_room_base.core import PanelConfig

        panel_config = PanelConfig(
            settings_key="DJ_MY_PANEL_SETTINGS",
            defaults={"LOAD_DEFAULT_CSS": True, "EXTRA_CSS": []},
        )

        # myapp/views.py
        from myapp.conf import panel_config

        context = panel_config.get_context(request, title="My Panel")
    """

    def __init__(
        self,
        settings_key: str,
        defaults: Optional[dict] = None,
        tools: Optional[list[PanelTool]] = None,
    ) -> None:
        self.settings_key = settings_key
        self.defaults = defaults or {}
        self.tools: list[PanelTool] = tools or []

        # This is used by the dj-control-room package to override settings for the panel
        # in order to provide a consistent interface for all panels. It is not needed
        # when using panels standalone.
        self._override_settings = {}

    def apply_override_settings(self, settings: dict) -> None:
        """Apply the DJ Control Room override settings to the panel config."""
        self._override_settings = settings

    def get_settings(self, key: Optional[str] = None) -> dict:
        """Return merged panel settings (defined settings overrides applied over defaults)."""
        # settings defined for the panel in the consuming project's app settings
        defined_settings = getattr(django_settings, self.settings_key, None) or {}

        # combine settings and follow the order of precedence
        # 0. builtins - package-wide defaults including permission keys (see ``PANEL_BUILTIN_DEFAULTS``)
        # 1. defaults - settings defined in a panel's conf.py
        # 2. override settings - settings defined in the dj-control-room package like
        # DJ_CONTROL_ROOM_SETTINGS = {
        #     "LOAD_DEFAULT_CSS": False,
        #     "EXTRA_CSS": ["dj_control_room_base/css/overrides.css"],
        #     "panels": {
        #         "dj_redis_panel": {
        #             "ALLOW_OPTION": True,
        #         }
        #     }
        # }
        # 3. defined settings - settings defined in the consuming project's app settings
        # DJ_REDIS_PANEL_SETTINGS = {
        #     "LOAD_DEFAULT_CSS": False,
        #     "ALLOW_OPTION": True,
        # }
        combined_settings = {
            **PANEL_BUILTIN_DEFAULTS,
            **self.defaults,
            **self._override_settings,
            **defined_settings,
        }
        if key is not None:
            return combined_settings.get(key)
        return combined_settings

    def get_admin_site(self) -> admin.AdminSite:
        """Return the ``AdminSite`` this panel registers on and renders against.

        Resolved from the ``ADMIN_SITE`` setting: a dotted import path to an
        ``AdminSite`` instance. It defaults to Django's default admin site
        (``"django.contrib.admin.site"``). The path is imported on every call
        rather than cached, so this can be used at ``ready()`` time (the site must
        be importable by then) and picks up changed settings in tests.

        Raises ``ImproperlyConfigured`` if the setting is not a string, cannot be
        imported, or does not point to an ``AdminSite`` instance.
        """
        path = self.get_settings("ADMIN_SITE") or PANEL_BUILTIN_DEFAULTS["ADMIN_SITE"]
        if not isinstance(path, str):
            raise ImproperlyConfigured(
                f"{self.settings_key}['ADMIN_SITE'] must be a dotted import path to an "
                "AdminSite instance (for example 'myproject.admin.custom_site'), "
                f"got {type(path).__name__}."
            )
        try:
            site = import_string(path)
        except ImportError as exc:
            raise ImproperlyConfigured(
                f"{self.settings_key}['ADMIN_SITE'] is set to {path!r}, which could "
                f"not be imported: {exc}"
            ) from exc
        if not isinstance(site, admin.AdminSite):
            raise ImproperlyConfigured(
                f"{self.settings_key}['ADMIN_SITE'] is set to {path!r}, which resolved "
                f"to {type(site).__name__!r} rather than an AdminSite instance."
            )
        return site

    def _resolve_permission_settings(self, scope: Optional[str] = None) -> dict:
        merged = self.get_settings()
        scope_map_raw = merged["SCOPE_PERMISSIONS"]
        scope_permissions = scope_map_raw if isinstance(scope_map_raw, dict) else {}
        panel_level = {
            "ALLOWED_GROUPS": merged["ALLOWED_GROUPS"],
            "REQUIRE_SUPERUSER": merged["REQUIRE_SUPERUSER"],
        }
        if scope is None:
            return panel_level
        scope_overrides = scope_permissions.get(scope, {})
        if not isinstance(scope_overrides, dict):
            scope_overrides = {}
        return {**panel_level, **scope_overrides}

    def _check_permission(self, user, scope: Optional[str] = None) -> bool:
        """Return True if ``user`` may access this panel or scope.

        Operates on a user object directly so it can be called outside of a
        request context (e.g. tool dispatch, management commands).

        Superusers bypass ``ALLOWED_GROUPS`` and panel-level gates (Django-admin
        style), but must still be staff for typical admin-backed views.
        """
        if not user.is_staff:
            return False
        if user.is_superuser:
            return True
        settings = self._resolve_permission_settings(scope)
        if settings["REQUIRE_SUPERUSER"]:
            return user.is_superuser
        allowed_groups = settings["ALLOWED_GROUPS"]
        allowed = allowed_groups if isinstance(allowed_groups, (list, tuple)) else ()
        if allowed:
            return user.groups.filter(name__in=allowed).exists()
        return True

    def has_permission(self, request: HttpRequest, scope: Optional[str] = None) -> bool:
        """Return True if the request's user may access this panel or scope."""
        return self._check_permission(request.user, scope)

    def permission_required(self, scope: Optional[str] = None):
        """Decorator: redirect anonymous users to admin site login; 403 otherwise if unauthorised."""

        def decorator(view_func):
            @functools.wraps(view_func)
            def wrapper(request, *args, **kwargs):
                if not request.user.is_authenticated:
                    return redirect_to_login(
                        request.get_full_path(),
                        login_url=reverse(
                            "admin:login", current_app=self.get_admin_site().name
                        ),
                    )
                if not self.has_permission(request, scope):
                    raise PermissionDenied
                return view_func(request, *args, **kwargs)

            return wrapper

        return decorator

    def get_css_context(self) -> dict:
        """Return the CSS injection context dict for use in templates.

        When ``THEME_AUTO_DETECT`` is enabled, detects a known admin skin
        from ``INSTALLED_APPS`` and prepends either its first-class adapter
        or a general light/dark pin to ``EXTRA_CSS`` before rendering
        ``<link>`` tags. Disable it to opt out and load adapters (or any
        other CSS) manually via ``EXTRA_CSS``. A path already listed in
        ``EXTRA_CSS`` is not duplicated.
        """
        settings = self.get_settings()
        paths = list(settings.get("EXTRA_CSS", []) or [])
        if settings.get("THEME_AUTO_DETECT", True) and settings.get(
            "LOAD_DEFAULT_CSS", True
        ):
            adapter = detect_theme_adapter_path()
            if adapter and adapter not in paths:
                paths = [adapter, *paths]
        links = []
        for path in paths:
            url = (
                path if path.startswith(("http://", "https://", "//")) else static(path)
            )
            links.append(format_html('<link rel="stylesheet" href="{}">', url))
        return {
            "dj_cr_load_default_css": bool(settings.get("LOAD_DEFAULT_CSS", True)),
            "dj_cr_extra_css": mark_safe("\n".join(links)),
        }

    def get_context(self, request: HttpRequest, **extra) -> dict:
        """
        Build a full template context for a panel view.

        Includes the admin context of the panel's ``ADMIN_SITE``, CSS injection, and
        any extra key/value pairs passed as keyword arguments (e.g. title="My Panel").
        """
        admin_site = self.get_admin_site()
        # Django's admin templates (the header links in admin/base.html, and the
        # breadcrumb in panel_base.html) reverse "admin:" URLs through
        # request.current_app. Point it at this panel's site, as Django's own admin
        # views do, so those links resolve against the right site.
        request.current_app = admin_site.name
        context = admin_site.each_context(request)
        context.update(self.get_css_context())
        context.update(extra)
        return context
