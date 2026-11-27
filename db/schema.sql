-- Firmware Rollout Platform: PostgreSQL schema matching the ERD.
-- Naming: camelCase in the API/ERD  <->  snake_case in SQL (serialNo <-> serial_no).
-- Every important invariant is enforced in the database so it holds even when several processes run at once.

CREATE TABLE members (
  id          uuid PRIMARY KEY,
  email       text NOT NULL UNIQUE,
  name        text NOT NULL,
  role        text NOT NULL CHECK (role IN ('ADMIN', 'DEVELOPER', 'QA', 'OPERATOR')),
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE device_groups (
  id                 uuid PRIMARY KEY,
  name               text NOT NULL,
  customer_name      text NOT NULL,
  region             text NOT NULL,
  timezone           text NOT NULL DEFAULT 'Asia/Ho_Chi_Minh',   -- IANA name, handles daylight saving time
  maintenance_start  time,                                        -- local time; NULL = updates allowed at any time
  maintenance_end    time,                                        -- may be earlier than start: window crosses midnight
  CHECK ((maintenance_start IS NULL) = (maintenance_end IS NULL))
);

CREATE TABLE firmware_versions (
  id                    uuid PRIMARY KEY,
  model                 text NOT NULL,
  version_no            text NOT NULL CHECK (version_no ~ '^\d+\.\d+\.\d+$'),
  release_notes         text NOT NULL DEFAULT '',
  checksum              text NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),   -- SHA-256: proves INTEGRITY only
  -- Manufacturer's digital signature on the image (made by the build system with a key in an HSM, not by the uploader):
  -- proves ORIGIN. The server checks it at upload; the bootloader (secure boot) checks it again before booting the image.
  signature             text NOT NULL CHECK (length(signature) >= 64),
  signing_key_id        text NOT NULL,                     -- allows key rotation: devices trust a set of keys
  -- Anti-downgrade counter. The device raises its stored counter (eFuse/RPMB) only AFTER committing the new image; the bootloader rejects
  -- images with a lower security_version. So A/B fallback before commit still works, after commit it does not.
  security_version      integer NOT NULL DEFAULT 0 CHECK (security_version >= 0),
  file_url              text NOT NULL,
  min_required_version  text NOT NULL CHECK (min_required_version ~ '^\d+\.\d+\.\d+$'),
  status                text NOT NULL DEFAULT 'UPLOADED' CHECK (status IN ('UPLOADED', 'APPROVED', 'DEPRECATED')),
  uploaded_by           uuid NOT NULL REFERENCES members(id),
  approved_by           uuid REFERENCES members(id),
  created_at            timestamptz NOT NULL DEFAULT now(),
  UNIQUE (model, version_no),
  UNIQUE (id, model),                                      -- target of the composite foreign key (id, model)
  CHECK (approved_by IS NULL OR approved_by <> uploaded_by),          -- four-eyes, even for ADMIN
  CHECK (status = 'UPLOADED' OR approved_by IS NOT NULL)               -- APPROVED/DEPRECATED must have an approver
);

CREATE TABLE devices (
  id                   uuid PRIMARY KEY,
  serial_no            text NOT NULL UNIQUE,
  model                text NOT NULL,
  hw_revision          text NOT NULL DEFAULT '',
  device_type          text NOT NULL CHECK (device_type IN ('SWITCH', 'ROUTER', 'ONT', 'ONU')),
  -- The device's real management channel. Every channel goes through the SAME task state machine; only the adapter differs:
  --   HTTPS_AGENT / TR069 (Periodic Inform ~ check-in, Download RPC ~ task, TransferComplete ~ result) / USP (TR-369):
  --     the device connects outward (pull), works through NAT.
  --   SSH_NETCONF: switches on the ISP management network are reachable by the server -> push is possible.
  --   OMCI_VIA_OLT: ONUs do not download themselves; the OLT is the agent and pushes the image over OMCI (G.988: two images, active/committed = A/B).
  mgmt_channel         text NOT NULL DEFAULT 'HTTPS_AGENT'
                       CHECK (mgmt_channel IN ('HTTPS_AGENT', 'TR069', 'USP', 'SSH_NETCONF', 'OMCI_VIA_OLT')),
  access_node_id       text,                             -- OLT/PON port of an ONU: failure domain, per-node concurrency limit
  group_id             uuid NOT NULL REFERENCES device_groups(id),
  current_firmware_id  uuid NOT NULL,
  last_check_in_at     timestamptz,                      -- connectivity = ONLINE if < 2 intervals: DERIVED, not stored
  UNIQUE (id, model),
  FOREIGN KEY (current_firmware_id, model) REFERENCES firmware_versions(id, model),  -- firmware must match the device model
  CHECK (mgmt_channel <> 'OMCI_VIA_OLT' OR (device_type = 'ONU' AND access_node_id IS NOT NULL))
);
CREATE INDEX devices_access_node ON devices (access_node_id) WHERE access_node_id IS NOT NULL;
CREATE INDEX devices_group_model ON devices (group_id, model, current_firmware_id);

CREATE TABLE campaigns (
  id                          uuid PRIMARY KEY,
  name                        text NOT NULL,
  campaign_type               text NOT NULL DEFAULT 'UPGRADE' CHECK (campaign_type IN ('UPGRADE', 'ROLLBACK')),
  firmware_id                 uuid NOT NULL REFERENCES firmware_versions(id),
  rollback_from_firmware_id   uuid REFERENCES firmware_versions(id),
  target_group_id             uuid NOT NULL REFERENCES device_groups(id),
  status                      text NOT NULL DEFAULT 'DRAFT'
                              CHECK (status IN ('DRAFT', 'SCHEDULED', 'RUNNING', 'PAUSED', 'COMPLETED', 'ABORTED')),
  paused_reason               text CHECK (paused_reason IN ('MANUAL', 'AUTO_THRESHOLD', 'WAVE_SUCCESS_BELOW_TARGET',
                                                            'CRITICAL_ERROR', 'FIRMWARE_DEPRECATED')),
  failure_threshold_percent   numeric(5, 2) NOT NULL CHECK (failure_threshold_percent > 0 AND failure_threshold_percent <= 50),
  max_concurrent_devices      integer NOT NULL CHECK (max_concurrent_devices > 0),
  max_per_access_node         integer NOT NULL DEFAULT 8 CHECK (max_per_access_node > 0),  -- OMCI is slow and ONUs share one PON
  ignore_maintenance_window   boolean NOT NULL DEFAULT false,
  created_by                  uuid NOT NULL REFERENCES members(id),
  scheduled_at                timestamptz,
  started_at                  timestamptz,
  finished_at                 timestamptz,
  version                     bigint NOT NULL DEFAULT 1,          -- optimistic lock for CAS start/pause/resume/abort
  CHECK ((status = 'PAUSED') = (paused_reason IS NOT NULL)),
  CHECK ((campaign_type = 'ROLLBACK') = (rollback_from_firmware_id IS NOT NULL)),
  CHECK (NOT ignore_maintenance_window OR campaign_type = 'ROLLBACK')
);
CREATE INDEX campaigns_status ON campaigns (status);
-- maxConcurrentDevices: download slots are granted in a transaction that starts with
--   SELECT 1 FROM campaigns WHERE id = $1 FOR UPDATE;   -- serialises slot grants for ONE campaign
-- and only then counts DOWNLOADING tasks. With plain 'count then hand out', 30 concurrent check-ins got 30 slots with a limit of 5
-- (test_concurrency.mjs, case 7). Only check-ins that actually receive a task enter this locked section, not every check-in.

CREATE TABLE campaign_waves (
  id                   uuid PRIMARY KEY,
  campaign_id          uuid NOT NULL REFERENCES campaigns(id),
  wave_no              integer NOT NULL CHECK (wave_no > 0),
  percent              integer NOT NULL CHECK (percent BETWEEN 1 AND 100),   -- cumulative: 1, 10, 50, 100
  min_success_percent  integer NOT NULL DEFAULT 98 CHECK (min_success_percent BETWEEN 1 AND 100),
  soak_minutes         integer NOT NULL DEFAULT 0 CHECK (soak_minutes >= 0),
  status               text NOT NULL DEFAULT 'PLANNED' CHECK (status IN ('PLANNED', 'ACTIVE', 'PASSED', 'FAILED', 'CANCELLED')),
  soak_until           timestamptz,
  started_at           timestamptz,
  finished_at          timestamptz,
  UNIQUE (campaign_id, wave_no),
  UNIQUE (id, campaign_id)
);
CREATE UNIQUE INDEX one_active_wave ON campaign_waves (campaign_id) WHERE status = 'ACTIVE';

CREATE TABLE device_tasks (
  id                uuid PRIMARY KEY,
  campaign_id       uuid NOT NULL REFERENCES campaigns(id),
  wave_id           uuid NOT NULL,
  device_id         uuid NOT NULL,
  model             text NOT NULL,                       -- copied from the device to enforce the composite foreign key
  from_firmware_id  uuid NOT NULL,
  to_firmware_id    uuid NOT NULL,
  status            text NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'DOWNLOADING', 'INSTALLING', 'VERIFYING',
                                      'SUCCESS', 'FAILED', 'TIMEOUT', 'ROLLED_BACK', 'CANCELLED')),
  lock_held         boolean NOT NULL DEFAULT true,       -- exclusive device lock
  had_incident      boolean NOT NULL DEFAULT false,      -- latched: was ever FAILED/TIMEOUT/ROLLED_BACK
  timed_out_from    text CHECK (timed_out_from IN ('DOWNLOADING', 'INSTALLING', 'VERIFYING')),
  attempt_count     integer NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 3),
  error_code        text,
  next_attempt_at   timestamptz NOT NULL DEFAULT now(),
  deadline_at       timestamptz,
  started_at        timestamptz,
  finished_at       timestamptz,
  version           bigint NOT NULL DEFAULT 1,
  UNIQUE (campaign_id, device_id),
  FOREIGN KEY (wave_id, campaign_id) REFERENCES campaign_waves(id, campaign_id),   -- the wave must belong to the same campaign
  FOREIGN KEY (device_id, model) REFERENCES devices(id, model),
  FOREIGN KEY (from_firmware_id, model) REFERENCES firmware_versions(id, model),
  FOREIGN KEY (to_firmware_id, model) REFERENCES firmware_versions(id, model),      -- compatibility rule enforced in the DB
  CHECK (from_firmware_id <> to_firmware_id),
  -- Unfinished states always hold the lock; safe terminal states never do;
  -- TIMEOUT alone keeps the lock until a check-in reconciles the device's real state.
  CHECK (status NOT IN ('PENDING', 'DOWNLOADING', 'INSTALLING', 'VERIFYING') OR lock_held),
  CHECK (status NOT IN ('SUCCESS', 'FAILED', 'ROLLED_BACK', 'CANCELLED') OR NOT lock_held),
  CHECK (status NOT IN ('FAILED', 'TIMEOUT', 'ROLLED_BACK') OR had_incident),
  CHECK ((status = 'TIMEOUT') <= (timed_out_from IS NOT NULL))
);
-- Requirement 9 invariant: a device has at most ONE task holding the lock, whatever the number of campaigns / processes.
CREATE UNIQUE INDEX one_lock_per_device ON device_tasks (device_id) WHERE lock_held;
-- The Engine inserts tasks in ascending device_id order (ORDER BY id) so two Engines cannot deadlock; on 40P01 retry the transaction.
CREATE INDEX tasks_campaign_status ON device_tasks (campaign_id, wave_id, status);   -- progress, wave gate
CREATE INDEX tasks_device ON device_tasks (device_id, started_at DESC);
CREATE INDEX tasks_deadline ON device_tasks (deadline_at) WHERE status IN ('DOWNLOADING', 'INSTALLING', 'VERIFYING');

-- Never create a task towards firmware that is not APPROVED (defence in depth on top of the application check).
CREATE FUNCTION task_target_must_be_approved() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT status FROM firmware_versions WHERE id = NEW.to_firmware_id) <> 'APPROVED' THEN
    RAISE EXCEPTION 'target firmware % is not APPROVED', NEW.to_firmware_id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER task_target_approved BEFORE INSERT ON device_tasks
  FOR EACH ROW EXECUTE FUNCTION task_target_must_be_approved();

-- A ROLLBACK campaign may not target an image with a lower security_version than the deprecated one: devices that committed it
-- will refuse the downgrade. Then you must 'roll forward': release a new fix with security_version >= the bad image.
CREATE FUNCTION rollback_respects_anti_rollback() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.campaign_type = 'ROLLBACK' AND
     (SELECT security_version FROM firmware_versions WHERE id = NEW.firmware_id) <
     (SELECT security_version FROM firmware_versions WHERE id = NEW.rollback_from_firmware_id) THEN
    RAISE EXCEPTION 'anti-rollback: target security_version is lower than the deprecated firmware; release a fixed build instead'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER campaign_anti_rollback BEFORE INSERT OR UPDATE OF firmware_id, rollback_from_firmware_id ON campaigns
  FOR EACH ROW EXECUTE FUNCTION rollback_respects_anti_rollback();

CREATE TABLE device_task_events (           -- fastest-growing table: partition by month in production
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  task_id      uuid NOT NULL REFERENCES device_tasks(id),
  attempt      integer NOT NULL,
  from_status  text NOT NULL,
  to_status    text NOT NULL,
  error_code   text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (task_id, attempt, to_status)     -- repeated report: INSERT ... ON CONFLICT DO NOTHING, never written twice
);

CREATE TABLE device_firmware_history (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  device_id       uuid NOT NULL,
  model           text NOT NULL,
  firmware_id     uuid NOT NULL,
  source_task_id  uuid REFERENCES device_tasks(id),   -- NULL: factory image / initial import
  installed_at    timestamptz NOT NULL DEFAULT now(),
  removed_at      timestamptz,
  FOREIGN KEY (device_id, model) REFERENCES devices(id, model),
  FOREIGN KEY (firmware_id, model) REFERENCES firmware_versions(id, model),
  CHECK (removed_at IS NULL OR removed_at >= installed_at)
);
CREATE UNIQUE INDEX one_open_history_row ON device_firmware_history (device_id) WHERE removed_at IS NULL;
CREATE INDEX history_by_firmware ON device_firmware_history (firmware_id) WHERE removed_at IS NULL;   -- find affected devices when firmware is deprecated

CREATE TABLE audit_logs (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  actor_type   text NOT NULL CHECK (actor_type IN ('HUMAN', 'DEVICE', 'SYSTEM')),
  actor_id     uuid REFERENCES members(id),          -- NULL for SYSTEM or DEVICE
  device_id    uuid REFERENCES devices(id),
  action       text NOT NULL,
  target_type  text NOT NULL,
  target_id    text NOT NULL,
  detail       jsonb NOT NULL DEFAULT '{}',
  created_at   timestamptz NOT NULL DEFAULT now(),
  CHECK ((actor_type = 'HUMAN')  = (actor_id IS NOT NULL)),
  CHECK ((actor_type = 'DEVICE') = (device_id IS NOT NULL))
);
CREATE INDEX audit_time ON audit_logs (created_at);
CREATE INDEX audit_target ON audit_logs (target_type, target_id);

-- The audit log is append-only.
CREATE FUNCTION audit_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_logs is append-only' USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit_logs
  FOR EACH ROW EXECUTE FUNCTION audit_is_append_only();

-- Outbox: events are written in the SAME transaction as the state change; a relay reads them and pushes them to the queue.
-- If the server dies between 'write DB' and 'publish to queue', no event is lost.
CREATE TABLE outbox_events (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  aggregate_id  uuid NOT NULL,
  event_type    text NOT NULL,
  payload       jsonb NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  published_at  timestamptz
);
CREATE INDEX outbox_unpublished ON outbox_events (id) WHERE published_at IS NULL;

-- ---------------------------------------------------------------------------------------------------------------
-- Multi-tenant (30 ISPs). Operators only work on the device groups assigned to them; DEVELOPER/QA/ADMIN are manufacturer-side
-- roles, not restricted. Enforced at two layers: API (out of scope returns 404 so existence is not revealed) and DB (RLS).
CREATE TABLE member_group_scopes (
  member_id  uuid NOT NULL REFERENCES members(id),
  group_id   uuid NOT NULL REFERENCES device_groups(id),
  PRIMARY KEY (member_id, group_id)
);

-- The Operator-facing app connects as role app_operator and sets app.member_id in every transaction
-- (SET LOCAL app.member_id = '<uuid>'). The table owner (migrations, Engine) is not restricted by RLS.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_operator') THEN CREATE ROLE app_operator NOLOGIN; END IF;
END $$;
GRANT SELECT ON device_groups, firmware_versions, member_group_scopes, campaign_waves TO app_operator;
GRANT SELECT, INSERT, UPDATE ON campaigns, devices, device_tasks TO app_operator;

CREATE FUNCTION operator_groups() RETURNS SETOF uuid LANGUAGE sql STABLE AS $$
  SELECT group_id FROM member_group_scopes
  WHERE member_id = nullif(current_setting('app.member_id', true), '')::uuid
$$;
ALTER TABLE campaigns ENABLE ROW LEVEL SECURITY;
CREATE POLICY campaigns_by_scope ON campaigns TO app_operator
  USING (target_group_id IN (SELECT operator_groups())) WITH CHECK (target_group_id IN (SELECT operator_groups()));
ALTER TABLE devices ENABLE ROW LEVEL SECURITY;
CREATE POLICY devices_by_scope ON devices TO app_operator
  USING (group_id IN (SELECT operator_groups())) WITH CHECK (group_id IN (SELECT operator_groups()));
ALTER TABLE device_tasks ENABLE ROW LEVEL SECURITY;
CREATE POLICY tasks_by_scope ON device_tasks TO app_operator
  USING (campaign_id IN (SELECT id FROM campaigns)) WITH CHECK (campaign_id IN (SELECT id FROM campaigns));
