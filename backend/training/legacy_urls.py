from django.urls import path
from django.views.decorators.cache import never_cache
from rest_framework.urlpatterns import format_suffix_patterns

from . import auth_views, legacy, legacy_sittings

app_name = 'api'
collection = {'get': 'list', 'post': 'write'}
item = {'get': 'retrieve', 'put': 'write', 'delete': 'destroy'}
urlpatterns = format_suffix_patterns([
    path('login/', never_cache(auth_views.password_login), {'legacy': True}, name='login'),
    path('questions/', never_cache(legacy.Questions.as_view(collection)), name='questions'),
    path('questions/<int:pk>/', never_cache(legacy.Questions.as_view(item)), name='question'),
    path('get_courses/', never_cache(legacy.CourseList.as_view({'get': 'list'})), name='get_courses'),
    path('course/<int:pk>/', never_cache(legacy.CourseList.as_view({'get': 'retrieve'})), name='get_course'),
    path('quizzes/', never_cache(legacy.Quizzes.as_view(collection)), name='quizzes'),
    path('quizzes/<int:pk>/', never_cache(legacy.Quizzes.as_view(item)), name='quiz'),
    path('questionpapers/', never_cache(legacy.Papers.as_view(collection)), name='questionpapers'),
    path('questionpapers/<int:pk>/', never_cache(legacy.Papers.as_view({**item, 'delete':'write'})), name='questionpaper'),
    path('start_quiz/<int:course_id>/<int:quiz_id>/',
         never_cache(legacy_sittings.AnswerPapers.as_view({'get': 'start', 'post': 'start'})), name='start_quiz'),
    path('answerpapers/', never_cache(legacy_sittings.AnswerPapers.as_view({'get': 'list', 'post': 'start'})), name='answerpapers'),
    path('validate/<int:answerpaper_id>/<int:question_id>/', legacy_sittings.validate, name='validators'),
    path('validate/<int:uid>/', legacy_sittings.poll, name='validator'),
    path('quit/<int:answerpaper_id>/', legacy_sittings.quit_quiz, name='quit_quiz'),
], allowed=['json'])
