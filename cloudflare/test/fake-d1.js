// A D1-compatible wrapper over node:sqlite, so tests run the real SQL from src/ against real SQLite.
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';

class Statement {
  constructor(db, sql, args = []) {
    this.db = db;
    this.sql = sql;
    this.args = args;
  }

  bind(...args) {
    return new Statement(this.db, this.sql, args.map((a) => (a === undefined ? null : a)));
  }

  async run() {
    const info = this.db.prepare(this.sql).run(...this.args);
    return { success: true, meta: { changes: Number(info.changes), last_row_id: Number(info.lastInsertRowid) } };
  }

  async all() {
    return { results: this.db.prepare(this.sql).all(...this.args).map((row) => ({ ...row })) };
  }

  async first(column) {
    const row = this.db.prepare(this.sql).get(...this.args);
    if (!row) return null;
    return column ? row[column] : { ...row };
  }
}

export class FakeD1 {
  constructor() {
    this.db = new DatabaseSync(':memory:');
    this.db.exec(readFileSync(new URL('../schema.sql', import.meta.url), 'utf8'));
  }

  prepare(sql) {
    return new Statement(this.db, sql);
  }

  /** One transaction per batch; batches run one after another, as D1 serialises them. */
  batch(statements) {
    const run = async () => {
      this.db.exec('BEGIN');
      try {
        const out = [];
        for (const statement of statements) out.push(await statement.run());
        this.db.exec('COMMIT');
        return out;
      } catch (error) {
        this.db.exec('ROLLBACK');
        throw error;
      }
    };
    const result = (this.queue || Promise.resolve()).then(run);
    this.queue = result.catch(() => {});
    return result;
  }

  rows(sql, ...args) {
    return this.db.prepare(sql).all(...args).map((row) => ({ ...row }));
  }
}
