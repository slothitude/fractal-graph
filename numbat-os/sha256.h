/* sha256.h — compact public-domain SHA-256 (Brad Conte style, unmodified
 * algorithm). Exposes the one helper the ledger needs: lowercase hex digest. */
#ifndef NUMBAT_SHA256_H
#define NUMBAT_SHA256_H

#include <stddef.h>

/* Writes 64 lowercase hex chars + NUL into out (must be >= 65 bytes). */
void sha256_hex(const unsigned char *data, size_t len, char *out65);

#endif
