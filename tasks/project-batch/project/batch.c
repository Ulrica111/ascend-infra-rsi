/* CPU 演示。统计实际循环批次和缓冲区大小，不测硬件吞吐。 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* 批次和缓冲区容量独立配置。 */
#define BATCH 2
#define CAPACITY 4
/* 固定输入包含不能整除的尾部。 */
int main(int argc, char **argv) {
    const char *path = getenv("RSI_RESULT");
    if (!path || argc != 2) return 2;
    int buf[CAPACITY], sum = 0, seen = 0, batches = 0;
    for (int start = 0; start < 17; start += BATCH) {
        int n = 17 - start < BATCH ? 17 - start : BATCH;
        for (int i = 0; i < n; ++i) buf[i] = start + i;
        for (int i = 0; i < n; ++i) sum += buf[i];
        seen += n;
        ++batches;
    }
    FILE *out = fopen(path, "w");
    if (!out) return 3;
    if (strcmp(argv[1], "check") == 0) {
        fprintf(out, "{\"checks\":{\"sum\":%s,\"tail\":%s}}",
                sum == 136 ? "true" : "false", seen == 17 ? "true" : "false");
    } else {
        fprintf(out, "{\"metrics\":{\"items_per_batch\":%.9f,\"buffer_size\":%zu}}",
                (double)seen / batches, sizeof(buf));
    }
    return fclose(out) != 0;
}
