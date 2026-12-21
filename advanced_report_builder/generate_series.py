from django.db.models import DateField, DateTimeField, Func
from django.db.models.expressions import RawSQL


class GenerateSeries(Func):
    function = 'GENERATE_SERIES'

    def __init__(self, start_date_field, end_date_field, interval='1 month', output_field=None):
        expressions = [
            start_date_field,
            end_date_field,
            RawSQL('%s', [interval]),
        ]
        super().__init__(*expressions, output_field=output_field)

    def _resolve_output_field(self):
        """A date for a series between two dates, else a date and time: the start and end can be different fields
        (created and modified), or a date and a date and time, and Django resolves no type from those."""
        start, end = (expression.output_field for expression in self.get_source_expressions()[:2])
        if start.get_internal_type() == end.get_internal_type() == 'DateField':
            return DateField()
        return DateTimeField()
