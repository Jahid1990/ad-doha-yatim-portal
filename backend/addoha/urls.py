from django.conf import settings
from django.urls import path, re_path
from django.views.static import serve

from portal import views

urlpatterns = [
    path('', views.index),
    path('api/state', views.state),
    path('api/photo/<slug:code>', views.photo_file),
    path('api/login', views.sign_in),
    path('api/admin-code', views.admin_code),
    path('api/logout', views.sign_out),
    path('api/signup', views.sign_up),
    path('api/set-password', views.set_first_password),
    path('api/change-password', views.change_password),
    path('api/prefs', views.save_prefs),
    path('api/donate', views.donate),
    path('api/admin/donation', views.record_donation),
    path('api/admin/verify', views.verify),
    path('api/admin/reject', views.reject),
    path('api/admin/approve', views.approve),
    path('api/admin/discard', views.discard),
    path('api/admin/cancel', views.cancel),
    path('api/admin/pay', views.pay),
    path('api/admin/yatim', views.add_yatim),
    path('api/admin/yatim-edit', views.edit_yatim),
    path('api/admin/donor', views.add_donor),
    path('api/admin/donor-edit', views.edit_donor),
    path('api/admin/newcode', views.new_code),
    path('api/admin/photo', views.set_photo),
    path('api/document/<int:pk>', views.document_file),
    path('api/admin/document', views.add_document),
    path('api/admin/document-remove', views.remove_document),
]
if settings.DEBUG:  # on the server, nginx serves the images itself
    urlpatterns.append(re_path(r'^images/(?P<path>.*)$', serve, {'document_root': settings.SITE_DIR / 'images'}))
