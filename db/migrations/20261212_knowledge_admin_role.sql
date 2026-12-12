-- Merger with Keystone: add the Knowledge admin role, who manages the documents
-- the assistant answers from. A Knowledge admin has no team and no wellbeing
-- data access; the existing triggers keep roles fixed after creation.
-- Also adds the fictional demo Knowledge admin used by Demo Access.
BEGIN;
ALTER TABLE identity.users
    DROP CONSTRAINT users_role_check,
    ADD CONSTRAINT users_role_check CHECK (role IN ('employee', 'manager', 'hr', 'knowledge_admin')),
    DROP CONSTRAINT users_role_team_check,
    ADD CONSTRAINT users_role_team_check CHECK (
        (role = 'employee' AND team_id IS NOT NULL)
        OR (role IN ('manager', 'hr', 'knowledge_admin') AND team_id IS NULL)
    );
INSERT INTO identity.users (user_id, sso_issuer, sso_subject, display_name, role)
VALUES ('00000000-0000-4000-8000-000000000301', 'https://sso.example.invalid', 'admin-knowledge', 'Rui Carvalho', 'knowledge_admin')
ON CONFLICT (sso_issuer, sso_subject) DO NOTHING;
COMMIT;
