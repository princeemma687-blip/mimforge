/* host check for the generated robot motion table (not shipped to QNX) */
#include <stdio.h>
#include "robot_task.h"
int main(void)
{
    int rc = robot_task_validate();
    printf("robot_task: steps=%d keyframes=%d validate=%d\n",
           ROBOT_STEP_COUNT, ROBOT_KEYFRAME_COUNT, rc);
    if (rc != 0) { printf("ROBOT_TASK INVALID at %d\n", rc); return 1; }
    printf("ROBOT_TASK OK\n");
    return 0;
}
