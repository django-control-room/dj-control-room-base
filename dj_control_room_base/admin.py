from django.contrib import admin

from dj_control_room_base.conf import panel_config
from dj_control_room_base.core import BasePanelAdmin
from .models import BasePanelPlaceholder


@admin.register(BasePanelPlaceholder, site=panel_config.get_admin_site())
class BasePanelPlaceholderAdmin(BasePanelAdmin):
    redirect_url_name = "dj_control_room_base:index"
    panel_config = panel_config
