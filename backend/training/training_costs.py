"""Training income and expenses. Never combine currencies or infer an exchange rate."""
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.db.models.functions import ExtractMonth
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .access import system_admin
from .i18n import translate
from .models import Course, TrainingCost
from .reporting import csv_response
from .services import audit


class Period(serializers.Serializer):
    year = serializers.IntegerField(min_value=1900, max_value=9998)
    currency = serializers.ChoiceField(choices=['USD', 'TWD'])
    page = serializers.IntegerField(min_value=1, max_value=1000000, default=1)
    export = serializers.ChoiceField(choices=['csv'], required=False)


class Entry(serializers.ModelSerializer):
    # A repeated key is handled transactionally below, including simultaneous submits.
    key = serializers.UUIDField()
    amount = serializers.RegexField(r'^(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?$')
    course = serializers.PrimaryKeyRelatedField(queryset=Course.objects.all())

    class Meta:
        model = TrainingCost
        fields = ('key', 'course', 'description', 'currency', 'kind', 'date', 'amount')

    def validate_amount(self, value):
        if Decimal(value) <= 0:
            raise serializers.ValidationError(translate('Enter an amount greater than zero.'))
        return int(Decimal(value) * 100)

    def validate_date(self, value):
        if not 1900 <= value.year <= 9998:
            raise serializers.ValidationError(translate('Invalid date range.'))
        return value


@transaction.atomic
def record(request):
    form = Entry(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    data['cents'] = data.pop('amount')
    key = data.pop('key')
    course = data.pop('course')
    data['course_id'] = course.pk
    row, created = TrainingCost.objects.get_or_create(key=key, defaults={**data, 'title': course.title})
    if created:
        audit(request.user, 'cost.recorded', row.pk, {'course': course.pk})
    elif row.voided_at or any(getattr(row, name) != value for name, value in data.items()):
        return Response({'detail': translate('This entry has already changed. Refresh and try again.')}, status=409)
    return Response({'id': row.pk}, status=201 if created else 200)


@api_view(['GET', 'POST'])
def costs(request):
    if not system_admin(request.user):
        raise PermissionDenied()
    if request.method == 'POST':
        return record(request)
    query = Period(data=request.query_params)
    query.is_valid(raise_exception=True)
    params = query.validated_data
    rows = TrainingCost.objects.filter(currency=params['currency'], voided_at=None,
                                       date__year=params['year'])
    ordered = rows.order_by('-date', '-pk')
    if params.get('export'):
        response = csv_response(
            ['Date', 'Course', 'Description', 'Type', 'Currency', 'Amount'],
            ((r.date, r.title, r.description, r.kind, r.currency, f'{Decimal(r.cents) / 100:.2f}')
             for r in ordered.iterator()), 'training-costs.csv',
        )
    else:
        months = rows.values(month=ExtractMonth('date')).annotate(
            expense=Sum('cents', filter=Q(kind='expense'), default=0),
            income=Sum('cents', filter=Q(kind='income'), default=0),
        ).order_by('month')
        start = (params['page'] - 1) * 25
        response = Response({
            'months': list(months), 'total': rows.count(),
            'items': list(ordered.values('id', 'date', 'title', 'description', 'kind', 'cents')[start:start + 25]),
        })
    response['Cache-Control'] = 'private, no-store'
    return response


@api_view(['DELETE'])
@transaction.atomic
def void_cost(request, pk):
    if not system_admin(request.user):
        raise PermissionDenied()
    row = get_object_or_404(TrainingCost.objects.select_for_update(), pk=pk, voided_at=None)
    row.voided_at = timezone.now()
    row.save(update_fields=['voided_at'])
    audit(request.user, 'cost.voided', pk, {'course': row.course_id})
    return Response(status=204)
