"""
Tests for the ADMIN_SITE setting: PanelConfig.get_admin_site() and how the
resolved site is used for the template context, the login redirect and the
links rendered by panel_base.html.
"""

from django.contrib import admin
from django.contrib.admin import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path

from dj_control_room_base.core import PanelConfig


User = get_user_model()


_SETTINGS_KEY = "DJ_TEST_PANEL_SETTINGS"

# A second admin site next to Django's default one. ``ADMIN_SITE`` points at it by
# dotted path, and this module doubles as the URLconf that mounts both sites.
custom_site = AdminSite(name="custom")
custom_site.site_header = "Custom Admin"

_CUSTOM_SITE_PATH = f"{__name__}.custom_site"
_MISSING_ATTRIBUTE_PATH = f"{__name__}.no_such_site"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("custom-admin/", custom_site.urls),
]


class TestPanelConfigGetAdminSite(TestCase):
    """Tests for PanelConfig.get_admin_site() - resolving the ADMIN_SITE setting."""

    def _make_config(self, defaults=None):
        return PanelConfig(settings_key=_SETTINGS_KEY, defaults=defaults)

    def test_defaults_to_django_default_admin_site(self):
        self.assertIs(self._make_config().get_admin_site(), admin.site)

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": _CUSTOM_SITE_PATH}})
    def test_resolves_dotted_path_to_custom_site(self):
        self.assertIs(self._make_config().get_admin_site(), custom_site)

    def test_panel_defaults_can_set_the_site(self):
        config = self._make_config(defaults={"ADMIN_SITE": _CUSTOM_SITE_PATH})
        self.assertIs(config.get_admin_site(), custom_site)

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": None}})
    def test_none_falls_back_to_default_site(self):
        self.assertIs(self._make_config().get_admin_site(), admin.site)

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": "tests.no_such_module.site"}})
    def test_unimportable_module_raises_improperly_configured(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            self._make_config().get_admin_site()
        self.assertIn("tests.no_such_module.site", str(ctx.exception))

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": _MISSING_ATTRIBUTE_PATH}})
    def test_missing_attribute_raises_improperly_configured(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            self._make_config().get_admin_site()
        self.assertIn(_MISSING_ATTRIBUTE_PATH, str(ctx.exception))

    @override_settings(
        **{_SETTINGS_KEY: {"ADMIN_SITE": "django.contrib.admin.sites.AdminSite"}}
    )
    def test_path_to_class_instead_of_instance_raises(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            self._make_config().get_admin_site()
        self.assertIn("AdminSite instance", str(ctx.exception))

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": custom_site}})
    def test_non_string_setting_raises_improperly_configured(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            self._make_config().get_admin_site()
        self.assertIn("dotted import path", str(ctx.exception))


class TestPanelConfigGetContextAdminSite(TestCase):
    """get_context() builds the admin context from the configured site."""

    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(
            username="staff", password="pass", is_staff=True
        )

    def _request(self):
        request = self.factory.get("/panel/")
        request.user = self.user
        return request

    def test_default_site_is_used_when_not_configured(self):
        request = self._request()
        context = PanelConfig(settings_key=_SETTINGS_KEY).get_context(request)
        self.assertEqual(context["site_header"], admin.site.site_header)
        self.assertEqual(request.current_app, "admin")

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": _CUSTOM_SITE_PATH}})
    def test_configured_site_is_used(self):
        request = self._request()
        context = PanelConfig(settings_key=_SETTINGS_KEY).get_context(request)
        self.assertEqual(context["site_header"], "Custom Admin")
        self.assertEqual(request.current_app, "custom")


@override_settings(ROOT_URLCONF=__name__)
class TestPermissionRequiredLoginRedirect(TestCase):
    """Anonymous users are sent to the login page of the configured admin site."""

    def _redirect(self):
        config = PanelConfig(settings_key=_SETTINGS_KEY)

        @config.permission_required()
        def view(request):
            pass  # pragma: no cover

        request = RequestFactory().get("/panel/")
        request.user = AnonymousUser()
        return view(request)

    def test_default_site_login_when_not_configured(self):
        response = self._redirect()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/admin/login/"))

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": _CUSTOM_SITE_PATH}})
    def test_configured_site_login(self):
        response = self._redirect()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/custom-admin/login/"))


@override_settings(ROOT_URLCONF=__name__)
class TestPanelBaseTemplateAdminLinks(TestCase):
    """panel_base.html links (breadcrumb and Django's header links) follow ADMIN_SITE."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="staff", password="pass", is_staff=True
        )

    def _render(self):
        request = RequestFactory().get("/panel/")
        request.user = self.user
        context = PanelConfig(settings_key=_SETTINGS_KEY).get_context(request)
        return render_to_string(
            "dj_control_room_base/panel_base.html", context, request=request
        )

    def test_default_site_links(self):
        html = self._render()
        self.assertIn('<a href="/admin/">', html)
        self.assertIn("/admin/password_change/", html)
        self.assertIn("/admin/logout/", html)

    @override_settings(**{_SETTINGS_KEY: {"ADMIN_SITE": _CUSTOM_SITE_PATH}})
    def test_configured_site_links(self):
        html = self._render()
        self.assertIn('<a href="/custom-admin/">', html)
        self.assertIn("/custom-admin/password_change/", html)
        self.assertIn("/custom-admin/logout/", html)
