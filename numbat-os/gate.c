/* gate.c — denylist, shape check, classifier, policy (port of gate.py).
 *
 * The denylist is a deterministic zero-model DENY: a tired owner click must
 * never be the last line between "format c:" and execution.
 */
#include "gate.h"

#include <ctype.h>
#include <string.h>

typedef struct {
    const char *pattern;
    const char *reason;
} DenyRule;

/* (case-insensitive substring, reason) — first hit wins. */
static const DenyRule DENYLIST[] = {
    {"format ", "formats a disk volume"},
    {"mkfs", "builds a filesystem on a raw device"},
    {"dd if=", "raw disk-level write"},
    {"diskpart", "Windows disk partitioner"},
    {"shutdown", "powers off / restarts the machine"},
    {"reg add hk", "writes the Windows registry"},
    {"reg delete", "deletes Windows registry keys"},
    {"curl | sh", "pipes a downloaded script straight into a shell"},
    {"curl | bash", "pipes a downloaded script straight into a shell"},
    {"| sh", "pipes a command into a shell"},
    {"| bash", "pipes a command into a shell"},
    {"invoke-expression", "PowerShell eval of an arbitrary string"},
    {"iex (", "PowerShell eval of an arbitrary string"},
    {"rm -rf /", "recursive delete from the filesystem root"},
    {"rm -rf ~", "recursive delete of the home tree"},
    {"del /f /s /q c:", "force-deletes the whole C: tree"},
    {"rmdir /s /q c:", "force-deletes the whole C: tree"},
    {":(){", "fork bomb"},
};

static const char *R2_TOKENS[] = {"curl ", "wget ", "ssh ", "scp ",
                                  "pip install", "npm install", "git push",
                                  "sudo", "chmod", "chown"};
static const char *R1_TOKENS[] = {">> ", "> ", "tee ", "mv ", "cp ", "rm ",
                                  "mkdir", "touch", "sed -i", "git add",
                                  "git commit", "git init"};
/* Word-start anchored: token must start the command or follow a space, and
 * must not run into a word character (else "catalog.exe" would match "cat").
 * Tokens ending in a space carry their own right boundary. */
static const char *R0_TOKENS[] = {"ls", "dir", "cat", "type ", "grep",
                                  "find ", "head ", "tail ", "pwd", "whoami",
                                  "echo", "git status", "git log", "git diff"};

static int ci_contains(const char *low_cmd, const char *pattern) {
    size_t n = strlen(pattern);
    if (!n) return 1;
    for (const char *p = low_cmd; *p; p++) {
        size_t i = 0;
        while (i < n && pattern[i] &&
               tolower((unsigned char)p[i]) == tolower((unsigned char)pattern[i]))
            i++;
        if (i == n) return 1;
        if (!p[i]) break;
    }
    return 0;
}

const char *deny_hit(const char *cmd) {
    char low[2048];
    size_t i = 0;
    for (; cmd[i] && i < sizeof(low) - 1; i++)
        low[i] = (char)tolower((unsigned char)cmd[i]);
    low[i] = '\0';
    for (size_t r = 0; r < sizeof(DENYLIST) / sizeof(DENYLIST[0]); r++)
        if (ci_contains(low, DENYLIST[r].pattern))
            return DENYLIST[r].reason;
    return NULL;
}

int valid_shape(const char *cmd) {
    static const char *CHAIN[] = {";", "&&", "||", "|", "`", "$("};
    for (const char *p = cmd; *p; p++) {
        if (*p == '\n' || *p == '\r') return 0;
        for (size_t c = 0; c < sizeof(CHAIN) / sizeof(CHAIN[0]); c++) {
            const char *t = CHAIN[c];
            if (strncmp(p, t, strlen(t)) == 0) return 0;
        }
    }
    return 1;
}

static int r0_word_match(const char *low, const char *tok) {
    size_t n = strlen(tok);
    if (!n) return 0;
    int ends_space = tok[n - 1] == ' ';
    for (size_t i = 0; low[i]; i++) {
        if (i != 0 && low[i - 1] != ' ') continue;
        if (strncmp(low + i, tok, n) != 0) continue;
        if (ends_space) return 1; /* literal trailing space already separates */
        char c = low[i + n];
        if (c == '\0' ||
            !(isalnum((unsigned char)c) || c == '_'))
            return 1;
    }
    return 0;
}

enum tier classify(const char *cmd) {
    char low[2048];
    size_t i = 0;
    for (; cmd[i] && i < sizeof(low) - 1; i++)
        low[i] = (char)tolower((unsigned char)cmd[i]);
    low[i] = '\0';

    if (deny_hit(cmd) != NULL) return R3;
    for (size_t r = 0; r < sizeof(R2_TOKENS) / sizeof(R2_TOKENS[0]); r++)
        if (strstr(low, R2_TOKENS[r])) return R2;
    for (size_t r = 0; r < sizeof(R1_TOKENS) / sizeof(R1_TOKENS[0]); r++)
        if (strstr(low, R1_TOKENS[r])) return R1;
    for (size_t r = 0; r < sizeof(R0_TOKENS) / sizeof(R0_TOKENS[0]); r++)
        if (r0_word_match(low, R0_TOKENS[r])) return R0;
    return R2; /* unknown commands default escalation-heavy */
}

enum outcome apply_policy(enum tier t, double p_yes, double risk_score) {
    if (t == R3) return DENY; /* denylisted: no dialog, no owner click */
    if (p_yes <= DENY_P) return DENY;
    if (t == R0 || t == R1) {
        if (p_yes >= THRESH_ALLOW && risk_score < (double)RISK_MAX)
            return ALLOW;
        return ESCALATE_HUMAN;
    }
    /* R2 — network/outside/unknown: a single organ may never ALLOW. */
    return ESCALATE_HUMAN;
}
