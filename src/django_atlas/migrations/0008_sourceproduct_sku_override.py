# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_atlas", "0007_alter_integrationevent_event_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="sourceproduct",
            name="sku_override",
            field=models.CharField(
                blank=True,
                help_text="Optional caller-supplied SKU for the RealProduct a push creates. NULL = generated SKU.",
                max_length=128,
                null=True,
            ),
        ),
    ]
