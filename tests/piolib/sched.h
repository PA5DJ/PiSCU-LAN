struct sched_param { int sched_priority; };
#define SCHED_FIFO 1
#define sched_setscheduler(pid, policy, param) ((void)(param), 0)
