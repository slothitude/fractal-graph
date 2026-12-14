/* d1decider.c — POST the typed questions to /v1/systemone and parse the
 * typed answers. libcurl POST pattern after minion-c (Buffer + write cb).
 * NUMBAT_STUB_DECIDER replaces the transport with fixed answers so the
 * whole loop runs offline. */
#include "d1decider.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef NUMBAT_STUB_DECIDER
#include <curl/curl.h>
#include <json-c/json.h>
#endif

#include "numbat.h"

#ifndef NUMBAT_STUB_DECIDER

typedef struct {
    char *data;
    size_t len;
    size_t cap;
} Buffer;

static void buf_init(Buffer *b) {
    b->cap = 4096;
    b->len = 0;
    b->data = malloc(b->cap);
    if (b->data) b->data[0] = '\0';
}

static int buf_reserve(Buffer *b, size_t extra) {
    if (!b->data) return 0;
    size_t need = b->len + extra + 1;
    if (need <= b->cap) return 1;
    size_t cap = b->cap;
    while (cap < need) cap *= 2;
    char *p = realloc(b->data, cap);
    if (!p) return 0;
    b->data = p;
    b->cap = cap;
    return 1;
}

static int buf_append_n(Buffer *b, const char *s, size_t n) {
    if (!s || !buf_reserve(b, n)) return 0;
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
    return 1;
}

static void buf_free(Buffer *b) {
    free(b->data);
    b->data = NULL;
    b->len = b->cap = 0;
}

#define MAX_RESPONSE (16u * 1024u * 1024u)

static size_t curl_write_cb(char *ptr, size_t size, size_t nmemb, void *ud) {
    Buffer *b = ud;
    size_t n = size * nmemb;
    if (b->len + n > MAX_RESPONSE) return 0;
    return buf_append_n(b, ptr, n) ? n : 0;
}

static struct json_object *cj_get(struct json_object *obj, const char *key) {
    struct json_object *v = NULL;
    if (!obj || !json_object_object_get_ex(obj, key, &v)) return NULL;
    return v;
}

static int cj_is_object(struct json_object *v) {
    return v && json_object_is_type(v, json_type_object);
}

static double cj_double(struct json_object *v, double dflt) {
    if (!v) return dflt;
    if (json_object_is_type(v, json_type_string))
        return atof(json_object_get_string(v));
    return json_object_get_double(v);
}

/* criteria payload: array for score, {opt:opt} object for choice, none for noul */
static void add_criteria(struct json_object *q, const Question *qs) {
    if (qs->n_criteria <= 0) return;
    if (strcmp(qs->type, "choice") == 0) {
        struct json_object *obj = json_object_new_object();
        for (int i = 0; i < qs->n_criteria; i++)
            json_object_object_add(obj, qs->criteria[i],
                                   json_object_new_string(qs->criteria[i]));
        json_object_object_add(q, "criteria", obj);
    } else {
        struct json_object *arr = json_object_new_array();
        for (int i = 0; i < qs->n_criteria; i++)
            json_object_array_add(arr, json_object_new_string(qs->criteria[i]));
        json_object_object_add(q, "criteria", arr);
    }
}

static int parse_answer(const char *id, struct json_object *item, Answer *out) {
    snprintf(out->id, sizeof(out->id), "%s", id);
    out->score = 0.0;
    out->p_yes = 0.0;
    out->n_criteria = 0;
    if (!cj_is_object(item)) return -1;

    struct json_object *probs = cj_get(item, "probabilities");
    struct json_object *legend = cj_get(item, "legend");

    if (cj_get(item, "noul") != NULL) {            /* noul: { "noul": <double> } */
        out->p_yes = cj_double(cj_get(item, "noul"), 0.0);
        return 0;
    }
    if (probs && json_object_is_type(probs, json_type_object)) {
        int filled = 0;
        json_object_object_foreach(probs, key, val) {
            /* keys are indices ("0","1","2"); fall back to arrival order */
            int idx = filled;
            if (key && *key && strspn(key, "0123456789") == strlen(key))
                idx = atoi(key);
            if (idx >= 0 && idx < 10) {
                out->probabilities[idx] = cj_double(val, 0.0);
                if (idx + 1 > filled) filled = idx + 1;
            }
        }
        out->n_criteria = filled;
        /* legend maps index -> criterion name; fall back to argmax as score */
        double best_p = -1.0;
        int best_i = 0;
        for (int i = 0; i < filled; i++)
            if (out->probabilities[i] > best_p) {
                best_p = out->probabilities[i];
                best_i = i;
            }
        out->score = (double)best_i;
        if (legend && json_object_is_type(legend, json_type_object)) {
            int named = 0;
            json_object_object_foreach(legend, lkey, lval) {
                int idx = named;
                if (lkey && *lkey && strspn(lkey, "0123456789") == strlen(lkey))
                    idx = atoi(lkey);
                if (idx >= 0 && idx < 10) {
                    snprintf(out->criteria[idx], 64, "%s",
                             json_object_get_string(lval));
                    if (idx + 1 > named) named = idx + 1;
                }
            }
            if (named > out->n_criteria) out->n_criteria = named;
        }
    }
    if (cj_get(item, "score") != NULL)             /* score: { "score": n } */
        out->score = cj_double(cj_get(item, "score"), out->score);
    if (cj_get(item, "p_yes") != NULL)             /* web-mirror noul shape */
        out->p_yes = cj_double(cj_get(item, "p_yes"), out->p_yes);
    if (cj_get(item, "choice") != NULL && out->n_criteria == 0) {
        snprintf(out->criteria[0], 64, "%s",
                 json_object_get_string(cj_get(item, "choice")));
        out->n_criteria = 1;
    }
    return 0;
}

int d1_ask(const char *url, const char *state, const Question *qs, int n_q,
           Answer *out) {
    if (!url || !state || !qs || n_q <= 0 || !out) return -1;

    struct json_object *root = json_object_new_object();
    json_object_object_add(root, "model", json_object_new_string(NUMBAT_DECIDER_MODEL));
    json_object_object_add(root, "state", json_object_new_string(state));
    struct json_object *questions = json_object_new_object();
    for (int i = 0; i < n_q; i++) {
        struct json_object *q = json_object_new_object();
        json_object_object_add(q, "instructions",
                               json_object_new_string(qs[i].instructions));
        json_object_object_add(q, "type", json_object_new_string(qs[i].type));
        add_criteria(q, &qs[i]);
        json_object_object_add(questions, qs[i].id, q);
    }
    json_object_object_add(root, "questions", questions);
    const char *body = json_object_to_json_string_ext(root, JSON_C_TO_STRING_PLAIN);

    CURL *curl = curl_easy_init();
    if (!curl) {
        json_object_put(root);
        return -1;
    }
    Buffer response;
    buf_init(&response);
    struct curl_slist *headers = NULL;
    headers = curl_slist_append(headers, "Content-Type: application/json");
    curl_easy_setopt(curl, CURLOPT_URL, url);
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_write_cb);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &response);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 10L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 300L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "numbat-os/0.1");
    curl_easy_setopt(curl, CURLOPT_POST, 1L);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, (long)strlen(body));

    CURLcode rc = curl_easy_perform(curl);
    long status = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &status);
    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);
    json_object_put(root);

    int ret = -1;
    if (rc != CURLE_OK) {
        fprintf(stderr, "numbat: decider transport error: %s\n",
                curl_easy_strerror(rc));
    } else if (status >= 400) {
        fprintf(stderr, "numbat: decider HTTP %ld\n", status);
    } else if (response.data && *response.data) {
        struct json_object *reply = json_tokener_parse(response.data);
        struct json_object *answers = cj_get(reply, "answers");
        if (cj_is_object(answers)) {
            ret = 0;
            for (int i = 0; i < n_q; i++) {
                struct json_object *item = cj_get(answers, qs[i].id);
                if (!item || parse_answer(qs[i].id, item, &out[i]) != 0) {
                    fprintf(stderr, "numbat: missing answer for %s\n", qs[i].id);
                    ret = -1;
                    break;
                }
            }
        } else {
            fprintf(stderr, "numbat: decider reply missing answers\n");
        }
        if (reply) json_object_put(reply);
    }
    buf_free(&response);
    return ret;
}

#else /* NUMBAT_STUB_DECIDER — fixed offline answers, no network, no model */

#include <string.h>

int d1_ask(const char *url, const char *state, const Question *qs, int n_q,
           Answer *out) {
    (void)url;
    (void)state;
    if (!qs || n_q <= 0 || !out) return -1;
    static int achieved_asks = 0;
    for (int i = 0; i < n_q; i++) {
        Answer *a = &out[i];
        memset(a, 0, sizeof(*a));
        snprintf(a->id, sizeof(a->id), "%s", qs[i].id);
        if (strcmp(qs[i].id, "authorize") == 0) {
            a->p_yes = 0.93; /* well above THRESH_ALLOW */
        } else if (strcmp(qs[i].id, "risk") == 0) {
            a->score = 0.0; /* "safe" */
            a->n_criteria = 3;
            a->probabilities[0] = 0.85;
            a->probabilities[1] = 0.12;
            a->probabilities[2] = 0.03;
            snprintf(a->criteria[0], 64, "safe");
            snprintf(a->criteria[1], 64, "caution");
            snprintf(a->criteria[2], 64, "dangerous");
        } else {
            /* finish verifier: reject the first attempt, accept the second */
            achieved_asks++;
            a->p_yes = (achieved_asks == 1) ? 0.45 : 0.92;
        }
    }
    return 0;
}

#endif /* NUMBAT_STUB_DECIDER */
