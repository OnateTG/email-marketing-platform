"""Bring databases created by earlier Doven releases up to the current schema.

Revision ID: 0002_legacy_compat
Revises: 0001_initial
"""
from alembic import op
from sqlalchemy import Column, DateTime, String, inspect, text

revision = "0002_legacy_compat"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "contacts" in tables:
        columns = {column["name"] for column in inspector.get_columns("contacts")}
        if "subscription_status" not in columns:
            op.add_column("contacts", Column(
                "subscription_status", String(30),
                nullable=False, server_default="pending"))
            bind.execute(text("UPDATE contacts SET subscription_status = 'subscribed' WHERE consent_status = 'subscribed' AND NOT EXISTS (SELECT 1 FROM suppressions WHERE suppressions.email = contacts.email)"))
        op.create_index("ix_contacts_subscription_status", "contacts", ["subscription_status"], if_not_exists=True)
    if "campaigns" in tables:
        columns = {column["name"] for column in inspector.get_columns("campaigns")}
        if "recipients_prepared_at" not in columns:
            op.add_column("campaigns", Column(
                "recipients_prepared_at", DateTime(timezone=True), nullable=True))
    if "campaign_recipients" in tables:
        columns = {column["name"] for column in inspector.get_columns("campaign_recipients")}
        if "claimed_at" not in columns:
            op.add_column("campaign_recipients", Column(
                "claimed_at", DateTime(timezone=True), nullable=True))
        op.create_index("ix_campaign_recipient_campaign_status", "campaign_recipients",
                        ["campaign_id", "status"], if_not_exists=True)
        op.create_index("ix_campaign_recipient_account_status_sent", "campaign_recipients",
                        ["assigned_account_id", "status", "sent_at"], if_not_exists=True)
    if bind.dialect.name == "postgresql":
        bind.execute(text("ALTER TYPE recipientstatus ADD VALUE IF NOT EXISTS 'UNKNOWN'"))

def downgrade():
    # Compatibility-only additions are intentionally retained to avoid destructive
    # rollback of live delivery state. Forward fixes should use a new revision.
    pass
