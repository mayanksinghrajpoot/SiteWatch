from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("sw.js", views.service_worker, name="service_worker"),
    path("push/key/", views.push_key, name="push_key"),
    path("push/subscribe/", views.push_subscribe, name="push_subscribe"),
    path("schedule/", views.schedule, name="schedule"),
    path("machines/", views.machine_list, name="machine_list"),
    path("trends/", views.trends, name="trends"),
    path("api/live-status/", views.live_status, name="live_status"),
    path("sites/", views.site_list, name="site_list"),
    path("sites/<int:pk>/", views.site_detail, name="site_detail"),
    path("equipment/<int:pk>/", views.equipment_detail, name="equipment_detail"),
    path("equipment/<int:pk>/qr.png", views.equipment_qr, name="equipment_qr"),
    path("equipment/<int:pk>/presence/", views.set_equipment_presence, name="equipment_presence"),
    path("inspect/new/", views.inspect_new, name="inspect_new"),
    path("inspections/", views.inspection_list, name="inspection_list"),
    path("inspections/export.csv", views.inspection_export, name="inspection_export"),
    path("inspections/<int:pk>/", views.inspection_detail, name="inspection_detail"),
    path("media/<path:path>", views.protected_media, name="protected_media"),
    path("alerts/", views.alert_list, name="alert_list"),
    path("alerts/<int:pk>/", views.alert_detail, name="alert_detail"),
    path("alerts/<int:pk>/assign/", views.assign_alert, name="assign_alert"),
    path("alerts/<int:pk>/close/", views.close_alert, name="close_alert"),
    path("alerts/<int:pk>/acknowledge/", views.acknowledge_alert, name="acknowledge_alert"),
    path("manage/", views.manage, name="manage"),
]
