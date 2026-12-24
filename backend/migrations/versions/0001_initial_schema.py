"""Create the Doven Marketing schema (frozen baseline).

Revision ID: 0001_initial
Revises:

This revision is an explicit snapshot of the schema as of release 0.11.1. It deliberately does NOT
call Base.metadata.create_all(): a metadata-driven baseline would silently pick up every future model
change on a fresh database and then collide with the later revision that adds the same column.
Future schema changes must be new revisions (0003, 0004, ...) that alter this baseline.

Tables and indexes that already exist (databases created by earlier releases through create_all)
are left untouched; revision 0002 brings those databases up to date.
"""
import sqlalchemy as sa
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TABLES = ['audiences', 'automations', 'contacts', 'email_templates', 'sending_accounts', 'sending_pools', 'suppressions', 'audience_contacts', 'automation_enrollments', 'campaigns', 'pool_members', 'automation_steps', 'campaign_recipients', 'delivery_events']
ENUM_TYPES = ['accountstatus', 'accounttype', 'automationstatus', 'campaignstatus', 'enrollmentstatus', 'recipientstatus']


_CREATED = set()


def _create_table(name, *columns, **kwargs):
    if sa.inspect(op.get_bind()).has_table(name):
        return  # created by an earlier release; revision 0002 adds whatever it is missing
    op.create_table(name, *columns, **kwargs)
    _CREATED.add(name)


def _create_index(index_name, table, columns, unique=False):
    # Only for tables created by this run. A legacy table may lack the indexed column entirely.
    if table in _CREATED:
        op.create_index(index_name, table, columns, unique=unique)


def upgrade():
    _create_table('audiences',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    _create_table('automations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('status', sa.Enum('DRAFT', 'ACTIVE', 'PAUSED', 'ARCHIVED', name='automationstatus'), nullable=False),
    sa.Column('trigger_event', sa.String(length=80), nullable=False),
    sa.Column('trigger_config', sa.JSON(), nullable=False),
    sa.Column('stop_on_engagement', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_automations_trigger_event'), 'automations', ['trigger_event'], unique=False)
    _create_table('contacts',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('first_name', sa.String(length=120), nullable=False),
    sa.Column('last_name', sa.String(length=120), nullable=False),
    sa.Column('attributes', sa.JSON(), nullable=False),
    sa.Column('consent_status', sa.String(length=30), nullable=False),
    sa.Column('subscription_status', sa.String(length=30), nullable=False),
    sa.Column('consent_source', sa.String(length=200), nullable=True),
    sa.Column('consent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_contacts_email'), 'contacts', ['email'], unique=True)
    _create_index(op.f('ix_contacts_subscription_status'), 'contacts', ['subscription_status'], unique=False)
    _create_table('email_templates',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('subject', sa.String(length=500), nullable=False),
    sa.Column('html_body', sa.Text(), nullable=False),
    sa.Column('text_body', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    _create_table('sending_accounts',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('account_type', sa.Enum('GMAIL', 'SMTP', name='accounttype'), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('display_name', sa.String(length=160), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'CONNECTED', 'NEEDS_REAUTH', 'DISABLED', 'ERROR', name='accountstatus'), nullable=False),
    sa.Column('config', sa.JSON(), nullable=False),
    sa.Column('encrypted_credentials', sa.Text(), nullable=True),
    sa.Column('daily_limit', sa.Integer(), nullable=True),
    sa.Column('hourly_limit', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_sending_accounts_email'), 'sending_accounts', ['email'], unique=True)
    _create_table('sending_pools',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('settings', sa.JSON(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    _create_table('suppressions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('reason', sa.String(length=40), nullable=False),
    sa.Column('source', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email', 'reason')
    )
    _create_index(op.f('ix_suppressions_email'), 'suppressions', ['email'], unique=False)
    _create_table('audience_contacts',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('audience_id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.ForeignKeyConstraint(['audience_id'], ['audiences.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('audience_id', 'contact_id')
    )
    _create_table('automation_enrollments',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('automation_id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.Enum('ACTIVE', 'PAUSED', 'COMPLETED', 'STOPPED', 'FAILED', name='enrollmentstatus'), nullable=False),
    sa.Column('current_step', sa.Integer(), nullable=False),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['automation_id'], ['automations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('automation_id', 'contact_id')
    )
    _create_index('ix_automation_enrollment_due', 'automation_enrollments', ['status', 'next_run_at'], unique=False)
    _create_index(op.f('ix_automation_enrollments_next_run_at'), 'automation_enrollments', ['next_run_at'], unique=False)
    _create_table('campaigns',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('status', sa.Enum('DRAFT', 'SCHEDULED', 'QUEUED', 'SENDING', 'PAUSED', 'COMPLETED', 'CANCELLED', 'FAILED', name='campaignstatus'), nullable=False),
    sa.Column('audience_id', sa.String(length=36), nullable=True),
    sa.Column('sending_pool_id', sa.String(length=36), nullable=True),
    sa.Column('subject', sa.String(length=500), nullable=False),
    sa.Column('preview_text', sa.String(length=500), nullable=False),
    sa.Column('sender_name', sa.String(length=160), nullable=False),
    sa.Column('reply_to', sa.String(length=320), nullable=True),
    sa.Column('html_body', sa.Text(), nullable=False),
    sa.Column('text_body', sa.Text(), nullable=False),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('recipients_prepared_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('settings', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['audience_id'], ['audiences.id'], ),
    sa.ForeignKeyConstraint(['sending_pool_id'], ['sending_pools.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    _create_table('pool_members',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('pool_id', sa.String(length=36), nullable=False),
    sa.Column('account_id', sa.String(length=36), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('weight', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['sending_accounts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['pool_id'], ['sending_pools.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('pool_id', 'account_id')
    )
    _create_table('automation_steps',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('automation_id', sa.String(length=36), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('campaign_id', sa.String(length=36), nullable=False),
    sa.Column('delay_minutes', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['automation_id'], ['automations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('automation_id', 'position'),
    sa.UniqueConstraint('campaign_id')
    )
    _create_index('ix_automation_step_order', 'automation_steps', ['automation_id', 'position'], unique=False)
    _create_table('campaign_recipients',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('campaign_id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'QUEUED', 'SENDING', 'SENT', 'DELIVERED', 'BOUNCED', 'FAILED', 'SUPPRESSED', 'UNKNOWN', name='recipientstatus'), nullable=False),
    sa.Column('assigned_account_id', sa.String(length=36), nullable=True),
    sa.Column('idempotency_key', sa.String(length=128), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('provider_message_id', sa.String(length=255), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['assigned_account_id'], ['sending_accounts.id'], ),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('campaign_id', 'contact_id'),
    sa.UniqueConstraint('idempotency_key')
    )
    _create_index('ix_campaign_recipient_account_status_sent', 'campaign_recipients', ['assigned_account_id', 'status', 'sent_at'], unique=False)
    _create_index('ix_campaign_recipient_campaign_status', 'campaign_recipients', ['campaign_id', 'status'], unique=False)
    _create_table('delivery_events',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('provider_event_id', sa.String(length=255), nullable=False),
    sa.Column('event_type', sa.String(length=30), nullable=False),
    sa.Column('recipient_id', sa.String(length=36), nullable=True),
    sa.Column('campaign_id', sa.String(length=36), nullable=True),
    sa.Column('account_id', sa.String(length=36), nullable=True),
    sa.Column('email', sa.String(length=320), nullable=True),
    sa.Column('target_url', sa.Text(), nullable=True),
    sa.Column('metadata_json', sa.JSON(), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['sending_accounts.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['recipient_id'], ['campaign_recipients.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider', 'provider_event_id')
    )
    _create_index('ix_delivery_event_account_created', 'delivery_events', ['account_id', 'created_at'], unique=False)
    _create_index('ix_delivery_event_recipient_type', 'delivery_events', ['recipient_id', 'event_type'], unique=False)
    _create_index(op.f('ix_delivery_events_email'), 'delivery_events', ['email'], unique=False)


def downgrade():
    bind = op.get_bind()
    for table in reversed(TABLES):
        op.execute(sa.text(f'DROP TABLE IF EXISTS "{table}"'))
    if bind.dialect.name == "postgresql":
        for enum_name in ENUM_TYPES:
            op.execute(sa.text(f'DROP TYPE IF EXISTS "{enum_name}"'))
