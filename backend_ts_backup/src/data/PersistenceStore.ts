import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

export type StoredRow = Record<string, string>;

export interface SeedTablePayload {
  tableName: string;
  pkColumn: string;
  columns: string[];
  rows: Array<{
    pkId: string;
    seqOrder: number;
    row: StoredRow;
  }>;
}

export interface StagedRowMutation {
  tableName: string;
  pkId: string;
  seqOrder: number;
  isInsert: boolean;
  beforeRow: StoredRow | null;
  afterRow: StoredRow;
}

export interface StagedAuditEntry {
  tenantId: string;
  plantId: string | null;
  actorUserId: string;
  actorRole: string;
  action: string;
  tableName: string;
  pkId: string;
  beforeRow: StoredRow | null;
  afterRow: StoredRow;
  createdAt: string;
}

export interface ScopedIdempotencyRecord {
  scopedKey: string;
  rawKey: string;
  tenantId: string;
  userId: string;
  operation: string;
  targetId: string;
  requestHash: string;
  statusCode: number;
  responseValue: unknown;
  createdAt: string;
}

export function buildScopedIdempotencyKey(
  tenantId: string,
  userId: string,
  operation: string,
  targetId: string,
  rawKey: string
): string {
  return `${tenantId}::${userId}::${operation}::${targetId}::${rawKey}`;
}

export interface TransactionBatch {
  rowMutations: StagedRowMutation[];
  versionUpdates: Array<{ entityKey: string; version: number; updatedAt: string }>;
  idempotencySaves: Array<ScopedIdempotencyRecord & { responseJson: string }>;
  auditEntries: StagedAuditEntry[];
}

export interface LoadedRuntimeState {
  tables: Map<string, StoredRow[]>;
  tableMeta: Map<string, { name: string; rowCount: number; columns: string[] }>;
  pkColumns: Map<string, string>;
  versions: Map<string, number>;
  idempotency: Map<string, ScopedIdempotencyRecord>;
}

/**
 * Durable runtime persistence adapter backed by built-in Node SQLite (WAL mode).
 * Keeps source CSV files strictly immutable after one-time seeding.
 */
export class PersistenceStore {
  public readonly dbPath: string;
  private db: DatabaseSync;

  constructor(dbPath?: string) {
    this.dbPath =
      dbPath ||
      process.env.SCM_DB_PATH ||
      path.resolve(import.meta.dirname, '../../data/scm_runtime.sqlite');

    if (this.dbPath !== ':memory:') {
      fs.mkdirSync(path.dirname(this.dbPath), { recursive: true });
    }

    this.db = new DatabaseSync(this.dbPath);
    this.configureDatabase();
  }

  private configureDatabase(): void {
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      PRAGMA synchronous = NORMAL;
      PRAGMA foreign_keys = ON;
      PRAGMA busy_timeout = 5000;

      CREATE TABLE IF NOT EXISTS runtime_meta (
        meta_key TEXT PRIMARY KEY,
        meta_value TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS table_meta (
        table_name TEXT PRIMARY KEY,
        pk_column TEXT NOT NULL,
        columns_json TEXT NOT NULL,
        row_count INTEGER NOT NULL
      );

      CREATE TABLE IF NOT EXISTS runtime_rows (
        table_name TEXT NOT NULL,
        pk_id TEXT NOT NULL,
        seq_order INTEGER NOT NULL,
        tenant_id TEXT,
        plant_id TEXT,
        row_json TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (table_name, pk_id),
        FOREIGN KEY (table_name) REFERENCES table_meta(table_name) ON DELETE CASCADE
      );

      CREATE INDEX IF NOT EXISTS idx_runtime_rows_table_seq
        ON runtime_rows(table_name, seq_order);

      CREATE TABLE IF NOT EXISTS entity_versions (
        entity_key TEXT PRIMARY KEY,
        version INTEGER NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS mutation_audit_log (
        seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id TEXT NOT NULL,
        plant_id TEXT,
        actor_user_id TEXT NOT NULL,
        actor_role TEXT NOT NULL,
        action TEXT NOT NULL,
        table_name TEXT NOT NULL,
        pk_id TEXT NOT NULL,
        before_json TEXT,
        after_json TEXT NOT NULL,
        created_at TEXT NOT NULL
      );
    `);

    // Migrate legacy idempotency_records safely: preserve ownership-attributable rows via mutation_audit_log
    // and archive unattributable rows rather than risking cross-user replay or losing trace visibility.
    const cols = this.db.prepare("PRAGMA table_info('idempotency_records')").all() as Array<{ name: string }>;
    const hasScopedKey = cols.some((c) => c.name === 'scoped_key');
    if (cols.length > 0 && !hasScopedKey) {
      const legacyRows = this.db
        .prepare('SELECT idempotency_key, request_hash, status_code, response_json, created_at FROM idempotency_records')
        .all() as Array<{
        idempotency_key: string;
        request_hash: string;
        status_code: number;
        response_json: string;
        created_at: string;
      }>;
      this.db.exec('BEGIN IMMEDIATE');
      try {
        this.db.exec('DROP TABLE idempotency_records;');
        this.createScopedIdempotencyTables();
        const findAudit = this.db.prepare(
          "SELECT tenant_id, actor_user_id, action, pk_id FROM mutation_audit_log WHERE pk_id = ? AND action = 'DECIDE_APPROVAL' ORDER BY seq_id DESC LIMIT 1"
        );
        const insertScoped = this.db.prepare(
          'INSERT OR IGNORE INTO idempotency_records (scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
        );
        const insertArchive = this.db.prepare(
          'INSERT OR REPLACE INTO legacy_idempotency_archive (raw_key, request_hash, status_code, response_json, migrated_at) VALUES (?, ?, ?, ?, ?)'
        );
        const migratedAt = new Date().toISOString();
        for (const lr of legacyRows) {
          let targetId = '';
          try {
            const parsed = JSON.parse(lr.response_json) as { id?: string; approvalId?: string };
            targetId = String(parsed?.id || parsed?.approvalId || '');
          } catch {
            targetId = '';
          }
          const audit = targetId
            ? (findAudit.get(targetId) as
                | { tenant_id: string; actor_user_id: string; action: string; pk_id: string }
                | undefined)
            : undefined;
          if (audit && audit.tenant_id && audit.actor_user_id && targetId) {
            const operation = 'POST:/approvals/decisions';
            const scopedKey = buildScopedIdempotencyKey(
              audit.tenant_id,
              audit.actor_user_id,
              operation,
              targetId,
              lr.idempotency_key
            );
            insertScoped.run(
              scopedKey,
              lr.idempotency_key,
              audit.tenant_id,
              audit.actor_user_id,
              operation,
              targetId,
              lr.request_hash || '__LEGACY_UNHASHED__',
              lr.status_code,
              lr.response_json,
              lr.created_at
            );
          } else {
            insertArchive.run(lr.idempotency_key, lr.request_hash || '', lr.status_code, lr.response_json, migratedAt);
          }
        }
        this.db.exec('COMMIT');
      } catch (err) {
        this.db.exec('ROLLBACK');
        throw err;
      }
    } else {
      this.createScopedIdempotencyTables();
    }

    // Non-destructively upgrade legacy 2-part user_plants pk_id (user_id:plant_id) to 3-part (user_id:tenant_id:plant_id)
    const userPlantRows = this.db
      .prepare(
        "SELECT pk_id, seq_order, tenant_id, plant_id, row_json, updated_at FROM runtime_rows WHERE table_name = 'user_plants'"
      )
      .all() as Array<{
      pk_id: string;
      seq_order: number;
      tenant_id: string | null;
      plant_id: string | null;
      row_json: string;
      updated_at: string;
    }>;
    const legacyUserPlantRows = userPlantRows.filter((r) => r.pk_id.split(':').length < 3);
    if (legacyUserPlantRows.length > 0) {
      this.db.exec('BEGIN IMMEDIATE');
      try {
        const delOld = this.db.prepare("DELETE FROM runtime_rows WHERE table_name = 'user_plants' AND pk_id = ?");
        const insNew = this.db.prepare(
          'INSERT OR REPLACE INTO runtime_rows (table_name, pk_id, seq_order, tenant_id, plant_id, row_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)'
        );
        for (const row of legacyUserPlantRows) {
          const parsed = JSON.parse(row.row_json) as StoredRow;
          const resolvedTenant = parsed.tenant_id || row.tenant_id || 'T001';
          const resolvedPlant = parsed.plant_id || row.plant_id || '';
          const newPk = `${parsed.user_id || ''}:${resolvedTenant}:${resolvedPlant}`;
          delOld.run(row.pk_id);
          insNew.run(
            'user_plants',
            newPk,
            row.seq_order,
            resolvedTenant,
            resolvedPlant || null,
            row.row_json,
            row.updated_at
          );
        }
        this.db.exec('COMMIT');
      } catch (err) {
        this.db.exec('ROLLBACK');
        throw err;
      }
    }
  }

  private createScopedIdempotencyTables(): void {
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS idempotency_records (
        scoped_key TEXT PRIMARY KEY,
        raw_key TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        operation TEXT NOT NULL,
        target_id TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        status_code INTEGER NOT NULL,
        response_json TEXT NOT NULL,
        created_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS legacy_idempotency_archive (
        raw_key TEXT PRIMARY KEY,
        request_hash TEXT NOT NULL,
        status_code INTEGER NOT NULL,
        response_json TEXT NOT NULL,
        migrated_at TEXT NOT NULL
      );
    `);
  }

  public isSeeded(): boolean {
    const stmt = this.db.prepare('SELECT meta_value FROM runtime_meta WHERE meta_key = ?');
    const row = stmt.get('csv_seeded_v1') as { meta_value?: string } | undefined;
    return row?.meta_value === 'true';
  }

  public seedInitialDataset(
    seedTables: SeedTablePayload[],
    initialVersions: Array<{ entityKey: string; version: number; updatedAt: string }>
  ): void {
    const now = new Date().toISOString();
    const insertMeta = this.db.prepare(
      'INSERT OR REPLACE INTO table_meta (table_name, pk_column, columns_json, row_count) VALUES (?, ?, ?, ?)'
    );
    const insertRow = this.db.prepare(
      'INSERT OR REPLACE INTO runtime_rows (table_name, pk_id, seq_order, tenant_id, plant_id, row_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)'
    );
    const insertVersion = this.db.prepare(
      'INSERT OR REPLACE INTO entity_versions (entity_key, version, updated_at) VALUES (?, ?, ?)'
    );
    const setSeeded = this.db.prepare(
      'INSERT OR REPLACE INTO runtime_meta (meta_key, meta_value) VALUES (?, ?)'
    );

    this.db.exec('BEGIN IMMEDIATE');
    try {
      for (const tbl of seedTables) {
        insertMeta.run(tbl.tableName, tbl.pkColumn, JSON.stringify(tbl.columns), tbl.rows.length);
        for (const item of tbl.rows) {
          insertRow.run(
            tbl.tableName,
            item.pkId,
            item.seqOrder,
            item.row.tenant_id || 'T001',
            item.row.plant_id || null,
            JSON.stringify(item.row),
            item.row.updated_at || item.row.created_at || now
          );
        }
      }
      for (const v of initialVersions) {
        insertVersion.run(v.entityKey, v.version, v.updatedAt);
      }
      setSeeded.run('csv_seeded_v1', 'true');
      setSeeded.run('seeded_at', now);
      this.db.exec('COMMIT');
    } catch (err) {
      this.db.exec('ROLLBACK');
      throw err;
    }
  }

  public loadAllState(): LoadedRuntimeState {
    const tables = new Map<string, StoredRow[]>();
    const tableMeta = new Map<string, { name: string; rowCount: number; columns: string[] }>();
    const pkColumns = new Map<string, string>();
    const versions = new Map<string, number>();
    const idempotency = new Map<string, ScopedIdempotencyRecord>();

    const metaRows = this.db
      .prepare('SELECT table_name, pk_column, columns_json, row_count FROM table_meta')
      .all() as Array<{ table_name: string; pk_column: string; columns_json: string; row_count: number }>;

    for (const m of metaRows) {
      tables.set(m.table_name, []);
      pkColumns.set(m.table_name, m.pk_column);
      tableMeta.set(m.table_name, {
        name: m.table_name,
        rowCount: m.row_count,
        columns: JSON.parse(m.columns_json) as string[],
      });
    }

    const dataRows = this.db
      .prepare('SELECT table_name, row_json FROM runtime_rows ORDER BY table_name ASC, seq_order ASC')
      .all() as Array<{ table_name: string; row_json: string }>;

    for (const r of dataRows) {
      const list = tables.get(r.table_name);
      if (list) {
        list.push(JSON.parse(r.row_json) as StoredRow);
      }
    }

    const verRows = this.db
      .prepare('SELECT entity_key, version FROM entity_versions')
      .all() as Array<{ entity_key: string; version: number }>;
    for (const v of verRows) {
      versions.set(v.entity_key, v.version);
    }

    const idemRows = this.db
      .prepare(
        'SELECT scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at FROM idempotency_records'
      )
      .all() as Array<{
      scoped_key: string;
      raw_key: string;
      tenant_id: string;
      user_id: string;
      operation: string;
      target_id: string;
      request_hash: string;
      status_code: number;
      response_json: string;
      created_at: string;
    }>;
    for (const id of idemRows) {
      idempotency.set(id.scoped_key, {
        scopedKey: id.scoped_key,
        rawKey: id.raw_key,
        tenantId: id.tenant_id,
        userId: id.user_id,
        operation: id.operation,
        targetId: id.target_id,
        requestHash: id.request_hash,
        statusCode: id.status_code,
        responseValue: JSON.parse(id.response_json),
        createdAt: id.created_at,
      });
    }

    return { tables, tableMeta, pkColumns, versions, idempotency };
  }

  public commitTransaction(batch: TransactionBatch): void {
    const now = new Date().toISOString();
    const upsertRow = this.db.prepare(
      'INSERT OR REPLACE INTO runtime_rows (table_name, pk_id, seq_order, tenant_id, plant_id, row_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)'
    );
    const updateMetaCount = this.db.prepare(
      'UPDATE table_meta SET row_count = (SELECT COUNT(*) FROM runtime_rows WHERE table_name = ?) WHERE table_name = ?'
    );
    const upsertVersion = this.db.prepare(
      'INSERT OR REPLACE INTO entity_versions (entity_key, version, updated_at) VALUES (?, ?, ?)'
    );
    const insertIdempotency = this.db.prepare(
      'INSERT OR IGNORE INTO idempotency_records (scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    );
    const insertAudit = this.db.prepare(
      'INSERT INTO mutation_audit_log (tenant_id, plant_id, actor_user_id, actor_role, action, table_name, pk_id, before_json, after_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    );

    this.db.exec('BEGIN IMMEDIATE');
    try {
      const affectedTables = new Set<string>();

      for (const m of batch.rowMutations) {
        upsertRow.run(
          m.tableName,
          m.pkId,
          m.seqOrder,
          m.afterRow.tenant_id || 'T001',
          m.afterRow.plant_id || null,
          JSON.stringify(m.afterRow),
          m.afterRow.updated_at || m.afterRow.created_at || now
        );
        affectedTables.add(m.tableName);
      }

      for (const tbl of affectedTables) {
        updateMetaCount.run(tbl, tbl);
      }

      for (const v of batch.versionUpdates) {
        upsertVersion.run(v.entityKey, v.version, v.updatedAt);
      }

      for (const id of batch.idempotencySaves) {
        insertIdempotency.run(
          id.scopedKey,
          id.rawKey,
          id.tenantId,
          id.userId,
          id.operation,
          id.targetId,
          id.requestHash,
          id.statusCode,
          id.responseJson,
          id.createdAt
        );
      }

      for (const a of batch.auditEntries) {
        insertAudit.run(
          a.tenantId,
          a.plantId,
          a.actorUserId,
          a.actorRole,
          a.action,
          a.tableName,
          a.pkId,
          a.beforeRow ? JSON.stringify(a.beforeRow) : null,
          JSON.stringify(a.afterRow),
          a.createdAt
        );
      }

      this.db.exec('COMMIT');
    } catch (err) {
      this.db.exec('ROLLBACK');
      throw err;
    }
  }

  public getAuditEntries(limit = 50): Array<Record<string, unknown>> {
    return this.db
      .prepare('SELECT * FROM mutation_audit_log ORDER BY seq_id DESC LIMIT ?')
      .all(limit) as Array<Record<string, unknown>>;
  }

  public close(): void {
    this.db.close();
  }
}
