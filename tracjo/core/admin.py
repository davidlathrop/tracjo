from django.contrib import admin

from .models import ConfigOption


@admin.register(ConfigOption)
class ConfigOptionAdmin(admin.ModelAdmin):
    list_display = ("section", "name", "value")
    list_filter = ("section",)
    search_fields = ("section", "name", "value")
