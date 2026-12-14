/* runner.h — run one shell command in a workspace; kill the tree on timeout. */
#ifndef NUMBAT_RUNNER_H
#define NUMBAT_RUNNER_H

/* Run `cmd` via /bin/sh -c with cwd=workspace. stdout+stderr are collected
 * into a growing buffer; the LAST cap-1 bytes land in out_tail (NUL-ended).
 * On timeout the child's process group is SIGKILLed, *timed_out = 1 and the
 * return is -1. Otherwise returns the child's exit code (128+signal on a
 * signal death). */
int run_command(const char *cmd, const char *workspace, int timeout_s,
                char *out_tail, int cap, int *timed_out);

#endif
