/* ledger.h — append-only round ledger with self-hashing records. */
#ifndef NUMBAT_LEDGER_H
#define NUMBAT_LEDGER_H

/* Append one JSON line to `path`. The record string should contain a
 * `"record_hash":""` placeholder; the hash is computed over exactly that
 * string (hash field empty), then the final line is written with
 * `"record_hash":"<64 hex>"` substituted in place of the empty value.
 * If the record has no record_hash field at all, one is appended before the
 * closing brace (hash still computed over the empty-hash form).
 * Returns 0 on success, -1 on error. */
int ledger_append(const char *path, const char *json_record);

#endif
