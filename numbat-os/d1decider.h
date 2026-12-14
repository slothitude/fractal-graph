/* d1decider.h — typed decisions over a /v1/systemone endpoint (libcurl).
 * Build with -DNUMBAT_STUB_DECIDER for fixed offline answers. */
#ifndef NUMBAT_D1DECIDER_H
#define NUMBAT_D1DECIDER_H

#include "numbat.h"

#define NUMBAT_DECIDER_URL_DEFAULT "http://127.0.0.1:8081/v1/systemone"
#define NUMBAT_DECIDER_MODEL "d1-2B"

/* POST {"model","state","questions":{id:{instructions,type,criteria}}} and
 * fill out[i] for each qs[i] (matched by id). Reply shapes: noul →
 * answers.id.noul (double); score → answers.id.score (double) +
 * probabilities {"0":p,...} + legend {"0":"safe",...}; choice →
 * answers.id.choice ("<opt>") + probabilities {opt:p}.
 * Returns 0 ok, -1 error. */
int d1_ask(const char *url, const char *state, const Question *qs, int n_q,
           Answer *out);

#endif
