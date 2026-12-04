"""statistiques admin agregees (aucune donnee d utilisateur)

Revision ID: 0006
Revises: 0005
"""
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    # SECURITY DEFINER : seule façon de COMPTER à travers tous les utilisateurs malgré la sécurité par ligne.
    # Elle ne renvoie que des totaux (nombres) : jamais une ligne, un texte, un nom d'entreprise, un profil ni une clé.
    op.execute("""
    CREATE FUNCTION admin_stats(p_month_start double precision) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
      SELECT jsonb_build_object(
        'users_total',      (SELECT count(*) FROM users),
        'users_active',     (SELECT count(*) FROM users WHERE is_active AND email_confirmed_at IS NOT NULL),
        'users_unconfirmed',(SELECT count(*) FROM users WHERE email_confirmed_at IS NULL),
        'users_locked',     (SELECT count(*) FROM users WHERE locked_until IS NOT NULL AND locked_until > now()),
        'sessions_active',  (SELECT count(*) FROM sessions WHERE expires_at > now() AND absolute_expires_at > now()),
        'tasks_queued',     (SELECT count(*) FROM tasks WHERE status = 'queued'),
        'tasks_running',    (SELECT count(*) FROM tasks WHERE status = 'running'),
        'tasks_24h',        COALESCE((SELECT jsonb_object_agg(status, n) FROM (SELECT status, count(*) AS n FROM tasks WHERE created_at > now() - interval '24 hours' GROUP BY status) t), '{}'::jsonb),
        'month_runs',       (SELECT count(*) FROM run_totals WHERE started >= p_month_start),
        'month_cost_usd',   COALESCE((SELECT sum(estimated_usd) FROM run_totals WHERE started >= p_month_start), 0),
        'month_calls',      COALESCE((SELECT sum(calls) FROM run_totals WHERE started >= p_month_start), 0),
        'companies_total',  (SELECT count(*) FROM companies),
        'jobs_total',       (SELECT count(*) FROM jobs),
        'crawl_cache_pages',(SELECT count(*) FROM crawl_cache)
      )
    $$""")
    op.execute("REVOKE ALL ON FUNCTION admin_stats(double precision) FROM PUBLIC")
    # Message affiché dans l'interface (allemand, comme le reste de l'interface)
    op.execute("""
    CREATE OR REPLACE FUNCTION recover_stale_tasks(p_seconds int, p_all boolean) RETURNS int
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
    DECLARE n int;
    BEGIN
      UPDATE tasks SET status = 'interrupted', finished_at = now(),
             error = 'Unterbrochen: Der Server wurde neu gestartet oder die Aufgabe antwortete nicht mehr. Du kannst sie neu starten.'
       WHERE status = 'running' AND (p_all OR heartbeat_at IS NULL OR heartbeat_at < now() - make_interval(secs => p_seconds));
      GET DIAGNOSTICS n = ROW_COUNT;
      RETURN n;
    END $$""")


def downgrade():
    op.execute("DROP FUNCTION IF EXISTS admin_stats(double precision)")
    op.execute("""
    CREATE OR REPLACE FUNCTION recover_stale_tasks(p_seconds int, p_all boolean) RETURNS int
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
    DECLARE n int;
    BEGIN
      UPDATE tasks SET status = 'interrupted', finished_at = now(),
             error = 'Interrompue : le serveur a redémarré ou la tâche ne répondait plus. Tu peux la relancer.'
       WHERE status = 'running' AND (p_all OR heartbeat_at IS NULL OR heartbeat_at < now() - make_interval(secs => p_seconds));
      GET DIAGNOSTICS n = ROW_COUNT;
      RETURN n;
    END $$""")
