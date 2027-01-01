from django.dispatch import Signal

model_report_save = Signal()

# A report has been copied (Duplicate, from its page or a dashboard): ``report`` is the original, ``new_report`` the
# copy. For what an app keeps of its own about a report, such as who may see it.
report_duplicated = Signal()
