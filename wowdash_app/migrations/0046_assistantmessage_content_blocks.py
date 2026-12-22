from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('wowdash_app', '0045_newslettersubscriber_socialaccount_websiteanalytics_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='assistantmessage',
            name='content_blocks',
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
