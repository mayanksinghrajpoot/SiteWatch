from django.contrib import admin

from .models import (
    Alert,
    ChecklistItem,
    ChecklistTemplate,
    CorrectiveAction,
    Equipment,
    Inspection,
    InspectionPhoto,
    InspectionResult,
    Profile,
    PushSubscription,
    Site,
)


class ChecklistItemInline(admin.TabularInline):
    model = ChecklistItem
    extra = 1


class InspectionResultInline(admin.TabularInline):
    model = InspectionResult
    extra = 0


class InspectionPhotoInline(admin.TabularInline):
    model = InspectionPhoto
    extra = 0


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role")
    list_filter = ("role",)


@admin.register(Site)
class SiteAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "created_at")
    search_fields = ("name", "address")


@admin.register(Equipment)
class EquipmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "site", "template", "status", "last_inspected_at")
    list_filter = ("status", "site")
    search_fields = ("name", "code")


@admin.register(ChecklistTemplate)
class ChecklistTemplateAdmin(admin.ModelAdmin):
    list_display = ("name",)
    inlines = [ChecklistItemInline]


@admin.register(Inspection)
class InspectionAdmin(admin.ModelAdmin):
    list_display = ("equipment", "inspector", "overall_result", "submitted_at")
    list_filter = ("overall_result",)
    inlines = [InspectionResultInline, InspectionPhotoInline]


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = ("message", "severity", "equipment", "created_at", "acknowledged_at", "resolved_at")
    list_filter = ("severity",)


@admin.register(CorrectiveAction)
class CorrectiveActionAdmin(admin.ModelAdmin):
    list_display = ("alert", "assignee", "due_on", "closed_at")


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("user", "created_at")
