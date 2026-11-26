from django.contrib import admin

from .models import PermissionRule


@admin.register(PermissionRule)
class PermissionRuleAdmin(admin.ModelAdmin):
    list_display = ("username", "action")
    search_fields = ("username", "action")
