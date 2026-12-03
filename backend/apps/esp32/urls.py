from django.urls import path

from .views import ESP32LogMealView, ESP32StatusView

urlpatterns = [
    path("log-meal", ESP32LogMealView.as_view(), name="esp32-log-meal"),
    path("status", ESP32StatusView.as_view(), name="esp32-status"),
]
