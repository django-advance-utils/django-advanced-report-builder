from django.urls import path
from django.views.generic import TemplateView

from report_builder_examples.themes import set_theme
from report_builder_examples.views.assistant import (
    AssistantDelete,
    AssistantPoll,
    AssistantSend,
    AssistantSettingsView,
    AssistantUndo,
    AssistantView,
)
from report_builder_examples.views.dashboards import ViewDashboard, ViewDashboards
from report_builder_examples.views.reports import (
    PermissionModal,
    ViewReport,
    ViewReports,
)
from report_builder_examples.views.targets import ViewTargets

app_name = 'report_builder_examples'


urlpatterns = [
    path(
        'example_link/<str:slug>',
        TemplateView.as_view(template_name='report_builder_examples/example_link.html'),
        name='example_link',
    ),
    path('', ViewReports.as_view(), name='index'),
    path('report/<str:slug>/', ViewReport.as_view(), name='view_report'),
    path('dashboards/', ViewDashboards.as_view(), name='dashboards_index'),
    path('dashboards/<str:slug>/', ViewDashboard.as_view(), name='view_dashboard'),
    path(
        'dashboards/edit/<str:slug>/',
        ViewDashboard.as_view(enable_edit=True),
        name='edit_dashboard',
    ),
    path('targets/', ViewTargets.as_view(), name='targets_index'),
    path('assistant/', AssistantView.as_view(), name='assistant'),
    path('assistant/settings/', AssistantSettingsView.as_view(), name='assistant_settings'),
    path('assistant/send/', AssistantSend.as_view(), name='assistant_send'),
    path('assistant/<int:chat_id>/', AssistantPoll.as_view(), name='assistant_poll'),
    path('assistant/<int:chat_id>/undo/<int:number>/', AssistantUndo.as_view(), name='assistant_undo'),
    path('assistant/<int:chat_id>/delete/', AssistantDelete.as_view(), name='assistant_delete'),
    path('theme/', set_theme, {'theme': ''}, name='set_theme_default'),
    path('theme/<str:theme>/', set_theme, name='set_theme'),
    path(
        'report/permission/<str:slug>/',
        PermissionModal.as_view(),
        name='permission_modal',
    ),
]
