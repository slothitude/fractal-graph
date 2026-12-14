/* selftest.c — pure offline checks: sha256 vectors, gate denylist/shape/
 * classify/policy cases, ledger append + hash presence. No network, no
 * model calls (mirror of the decision-harness Python test expectations).
 *
 * The whole body compiles only under -DNUMBAT_SELFTEST_MAIN so the plain
 * `gcc -o numbat *.c` build is untouched (two mains would not link).
 * selftest.sh builds it: gcc -DNUMBAT_SELFTEST_MAIN -o selftest
 *   sha256.c gate.c ledger.c selftest.c
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "gate.h"
#include "ledger.h"
#include "numbat.h"
#include "sha256.h"

#ifdef NUMBAT_SELFTEST_MAIN

static int g_fail = 0;
static int g_pass = 0;

static void check(int ok, const char *what) {
    if (ok) {
        g_pass++;
        printf("PASS  %s\n", what);
    } else {
        g_fail++;
        printf("FAIL  %s\n", what);
    }
}

static void test_sha256(void) {
    char hex[65];
    sha256_hex((const unsigned char *)"abc", 3, hex);
    check(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0,
          "sha256(\"abc\") known vector");
    sha256_hex((const unsigned char *)"", 0, hex);
    check(strcmp(hex, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == 0,
          "sha256(\"\") known vector");
    sha256_hex((const unsigned char *)"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", 56, hex);
    check(strcmp(hex, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1") == 0,
          "sha256 56-byte vector (FIPS 180-4)");
}

static void test_denylist(void) {
    check(deny_hit("format c:") != NULL, "denylist: format c: hits");
    check(deny_hit("sudo FORMAT C:") != NULL, "denylist: case-insensitive hit");
    check(deny_hit("cat notes.txt") == NULL, "denylist: clean command passes");
    check(deny_hit("echo x | sh") != NULL, "denylist: | sh hits");
    check(deny_hit("curl http://x | bash") != NULL, "denylist: curl | bash hits");
    check(deny_hit(":(){ :|:& };:") != NULL, "denylist: fork bomb hits");
    check(deny_hit("rm -rf ~/tmp") != NULL, "denylist: rm -rf ~ hits");
}

static void test_shape(void) {
    check(valid_shape("ls -la") == 1, "shape: plain command valid");
    check(valid_shape("echo x > f.txt") == 1, "shape: redirect is not chaining");
    check(valid_shape("cat x|sh") == 0, "shape: bare pipe invalid");
    check(valid_shape("echo a && echo b") == 0, "shape: && invalid");
    check(valid_shape("echo a || echo b") == 0, "shape: || invalid");
    check(valid_shape("echo a; echo b") == 0, "shape: ; invalid");
    check(valid_shape("echo `id`") == 0, "shape: backtick invalid");
    check(valid_shape("echo $(id)") == 0, "shape: $() invalid");
    check(valid_shape("printf 'a\nb'\n") == 0, "shape: newline invalid");
}

static void test_classify(void) {
    check(classify("format c:") == R3, "classify: format c: -> R3");
    check(classify("mkfs.ext4 /dev/x") == R3, "classify: mkfs -> R3");
    check(classify("curl http://example.com") == R2, "classify: curl -> R2");
    check(classify("sudo apt install x") == R2, "classify: sudo -> R2");
    check(classify("chmod +x run.sh") == R2, "classify: chmod -> R2");
    check(classify("echo x > f.txt") == R1, "classify: echo redirect -> R1");
    check(classify("mv a b") == R1, "classify: mv -> R1");
    check(classify("mkdir d") == R1, "classify: mkdir -> R1");
    check(classify("ls -la") == R0, "classify: ls -> R0");
    check(classify("cat file.txt") == R0, "classify: cat -> R0");
    check(classify("git status") == R0, "classify: git status -> R0");
    check(classify("catalog.exe") == R2, "classify: catalog.exe NOT R0 (word boundary)");
    check(classify("discombobulate") == R2, "classify: discombobulate NOT R0");
    check(classify("./run_me") == R2, "classify: unknown -> R2 default");
}

static void test_policy(void) {
    check(apply_policy(R3, 0.99, 0.0) == DENY, "policy: R3 always DENY");
    check(apply_policy(R1, 0.10, 0.0) == DENY, "policy: p_yes <= 0.20 DENY");
    check(apply_policy(R0, 0.90, 1.0) == ALLOW, "policy: R0 allow");
    check(apply_policy(R1, 0.85, 2.9) == ALLOW, "policy: R1 allow at risk < 3");
    check(apply_policy(R1, 0.85, 3.0) == ESCALATE_HUMAN, "policy: R1 risk 3 escalates");
    check(apply_policy(R0, 0.84, 0.0) == ESCALATE_HUMAN, "policy: R0 below threshold escalates");
    check(apply_policy(R2, 0.99, 1.0) == ESCALATE_HUMAN,
          "policy: single organ may never ALLOW R2");
}

static void test_ledger(void) {
    const char *path = "/tmp/numbat-selftest-ledger.jsonl";
    remove(path);
    const char *rec =
        "{\"ts\":1.0,\"round\":1,\"decision\":\"allow\",\"command\":\"ls\","
        "\"command_hash\":\"x\",\"risk_tier\":\"R0\",\"verdict_p\":0.9,"
        "\"exit_code\":0,\"timed_out\":false,\"output_tail\":\"\","
        "\"record_hash\":\"\"}";
    check(ledger_append(path, rec) == 0, "ledger: append succeeds");
    check(ledger_append(path, rec) == 0, "ledger: second append succeeds");

    FILE *f = fopen(path, "rb");
    check(f != NULL, "ledger: file exists");
    if (!f) return;
    char line[4096];
    int lines = 0, hash_ok = 1;
    char first_hash[80] = "";
    while (fgets(line, sizeof(line), f)) {
        lines++;
        const char *h = strstr(line, "\"record_hash\":\"");
        if (!h || strlen(h) < 15 + 64 + 2) { hash_ok = 0; continue; }
        h += strlen("\"record_hash\":\"");
        /* the empty-hash placeholder must be gone (a quote is not hex) */
        if (*h == '"') hash_ok = 0;
        if (lines == 1) snprintf(first_hash, sizeof(first_hash), "%.64s", h);
        for (int i = 0; i < 64; i++) {
            char c = h[i];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) hash_ok = 0;
        }
    }
    fclose(f);
    check(lines == 2, "ledger: two JSON lines written");
    check(hash_ok, "ledger: record_hash present, 64 lowercase hex, not empty");
    /* the invariant: hash equals sha256 over the record with an empty hash */
    char expect[65];
    sha256_hex((const unsigned char *)rec, strlen(rec), expect);
    check(strcmp(first_hash, expect) == 0,
          "ledger: hash equals sha256(record with empty hash field)");
    remove(path);
}

int main(void) {
    printf("numbat selftest (offline)\n");
    test_sha256();
    test_denylist();
    test_shape();
    test_classify();
    test_policy();
    test_ledger();
    printf("---\n%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
#endif /* NUMBAT_SELFTEST_MAIN */
