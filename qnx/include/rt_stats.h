/*
 * rt_stats.h - deadline / jitter statistics for periodic real-time
 * work.
 *
 * One shared implementation used by both builds:
 *
 *   - host: fed from the timing controller's recorded cycle periods
 *     (virtual clock) and checked against tc_get_result();
 *   - QNX target: fed from the control loop's measured iteration
 *     periods (PAL clock, ClockCycles() on target) to produce the
 *     deadline/jitter evidence the submission reports - worst case
 *     first, not averages alone.
 *
 * Samples up to RT_STATS_MAX_SAMPLES are stored so that jitter (max
 * deviation from the final mean) and the standard deviation are exact
 * over the stored window; count / min / max / deadline accounting
 * always cover every sample ever added.
 */
#ifndef MIMFORGE_RT_STATS_H
#define MIMFORGE_RT_STATS_H

#include <stdint.h>

#define RT_STATS_MAX_SAMPLES 1024u

typedef struct {
    uint64_t deadline_ns;      /* 0 = no deadline accounting          */
    uint32_t count;            /* all samples added                   */
    uint32_t stored;           /* samples kept (<= RT_STATS_MAX_SAMPLES) */
    uint64_t samples[RT_STATS_MAX_SAMPLES];
    uint64_t sum_ns;
    uint64_t min_ns;
    uint64_t max_ns;
    uint32_t deadline_misses;  /* samples strictly over the deadline  */
    uint64_t worst_lateness_ns; /* max(sample - deadline), 0 if none  */
} rt_stats_t;

void rt_stats_init(rt_stats_t *s, uint64_t deadline_ns);
void rt_stats_add(rt_stats_t *s, uint64_t sample_ns);

uint32_t rt_stats_count(const rt_stats_t *s);
uint64_t rt_stats_min_ns(const rt_stats_t *s);
uint64_t rt_stats_max_ns(const rt_stats_t *s);
double rt_stats_mean_ns(const rt_stats_t *s);
/* Max |sample - mean| over the stored samples; 0 when empty. */
double rt_stats_jitter_ns(const rt_stats_t *s);
/* Population standard deviation over the stored samples. */
double rt_stats_stddev_ns(const rt_stats_t *s);
uint32_t rt_stats_deadline_misses(const rt_stats_t *s);
uint64_t rt_stats_worst_lateness_ns(const rt_stats_t *s);

#endif /* MIMFORGE_RT_STATS_H */
