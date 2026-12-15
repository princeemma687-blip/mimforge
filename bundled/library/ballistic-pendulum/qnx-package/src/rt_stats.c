/*
 * rt_stats.c - see rt_stats.h. Pure computation, no platform calls.
 */
#include "rt_stats.h"

#include <math.h>
#include <string.h>

void rt_stats_init(rt_stats_t *s, uint64_t deadline_ns) {
    memset(s, 0, sizeof(*s));
    s->deadline_ns = deadline_ns;
    s->min_ns = UINT64_MAX;
}

void rt_stats_add(rt_stats_t *s, uint64_t sample_ns) {
    s->count++;
    s->sum_ns += sample_ns;
    if (sample_ns < s->min_ns) s->min_ns = sample_ns;
    if (sample_ns > s->max_ns) s->max_ns = sample_ns;
    if (s->stored < RT_STATS_MAX_SAMPLES)
        s->samples[s->stored++] = sample_ns;
    if (s->deadline_ns != 0 && sample_ns > s->deadline_ns) {
        s->deadline_misses++;
        uint64_t late = sample_ns - s->deadline_ns;
        if (late > s->worst_lateness_ns) s->worst_lateness_ns = late;
    }
}

uint32_t rt_stats_count(const rt_stats_t *s) { return s->count; }

uint64_t rt_stats_min_ns(const rt_stats_t *s) {
    return s->count == 0 ? 0 : s->min_ns;
}

uint64_t rt_stats_max_ns(const rt_stats_t *s) { return s->max_ns; }

double rt_stats_mean_ns(const rt_stats_t *s) {
    if (s->count == 0) return 0.0;
    return (double)s->sum_ns / (double)s->count;
}

double rt_stats_jitter_ns(const rt_stats_t *s) {
    if (s->stored == 0) return 0.0;
    double mean = rt_stats_mean_ns(s);
    double jitter = 0.0;
    for (uint32_t i = 0; i < s->stored; i++) {
        double d = (double)s->samples[i] - mean;
        if (d < 0) d = -d;
        if (d > jitter) jitter = d;
    }
    return jitter;
}

double rt_stats_stddev_ns(const rt_stats_t *s) {
    if (s->stored == 0) return 0.0;
    double mean = rt_stats_mean_ns(s);
    double acc = 0.0;
    for (uint32_t i = 0; i < s->stored; i++) {
        double d = (double)s->samples[i] - mean;
        acc += d * d;
    }
    return sqrt(acc / (double)s->stored);
}

uint32_t rt_stats_deadline_misses(const rt_stats_t *s) {
    return s->deadline_misses;
}

uint64_t rt_stats_worst_lateness_ns(const rt_stats_t *s) {
    return s->worst_lateness_ns;
}
