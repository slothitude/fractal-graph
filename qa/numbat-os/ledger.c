/* ledger.c — one JSON line per round; each line carries the sha256 of its
 * own content with the record_hash field empty (tamper-evident append-only). */
#include "ledger.h"

#include <stdio.h>
#include <string.h>

#include "sha256.h"

#define EMPTY_HASH "\"record_hash\":\"\""
#define EMPTY_HASH_LEN (sizeof(EMPTY_HASH) - 1)

int ledger_append(const char *path, const char *json_record) {
    if (!path || !json_record) return -1;

    /* Mutable copy without trailing whitespace/newline. */
    size_t n = strlen(json_record);
    while (n && (json_record[n - 1] == '\n' || json_record[n - 1] == '\r' ||
                 json_record[n - 1] == ' '))
        n--;

    char buf[8192];
    if (n >= sizeof(buf)) return -1;
    memcpy(buf, json_record, n);
    buf[n] = '\0';

    /* Hash input: the exact record with an empty record_hash field. */
    char hashable[8192];
    if (strstr(buf, EMPTY_HASH)) {
        snprintf(hashable, sizeof(hashable), "%s", buf);
    } else {
        const char *brace = strrchr(buf, '}');
        if (!brace) return -1;
        size_t head = (size_t)(brace - buf);
        if (head + 1 + EMPTY_HASH_LEN + 1 >= sizeof(hashable)) return -1;
        memcpy(hashable, buf, head);
        hashable[head] = '\0';
        strcat(hashable, ",");
        strcat(hashable, EMPTY_HASH);
        strcat(hashable, "}");
    }

    char hex[65];
    sha256_hex((const unsigned char *)hashable, strlen(hashable), hex);

    /* Final line: the hashable record with the empty hash filled in. */
    const char *slot = strstr(hashable, EMPTY_HASH);
    if (!slot) return -1;
    char line[8192];
    size_t head = (size_t)(slot - hashable);
    int written = snprintf(line, sizeof(line), "%.*s\"record_hash\":\"%s\"%s",
                           (int)head, hashable, hex,
                           hashable + head + EMPTY_HASH_LEN);
    if (written < 0 || (size_t)written >= sizeof(line)) return -1;

    FILE *f = fopen(path, "a");
    if (!f) return -1;
    int ok = fprintf(f, "%s\n", line) > 0;
    if (fclose(f) != 0) ok = 0;
    return ok ? 0 : -1;
}
