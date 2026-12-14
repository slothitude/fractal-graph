/* proposer.h — one shell command per round, never self-approved. */
#ifndef NUMBAT_PROPOSER_H
#define NUMBAT_PROPOSER_H

/* Build the proposer prompt, ask gpt-bridge (site gpt) and parse the JSON
 * contract reply. On success fills cmd_out (NUL-ended), *finish and
 * summary_out; returns 0. A malformed reply returns -1 (the caller
 * escalates/refuses). last_obs may be "" on the first round.
 * With -DNUMBAT_STUB_DECIDER the reply is scripted offline. */
int propose(const char *goal, const char *last_obs, int round_no,
            int max_rounds, char *cmd_out, int cmd_cap, int *finish,
            char *summary_out);

#endif
