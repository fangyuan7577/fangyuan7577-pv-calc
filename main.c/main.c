#include "log.h"

int main(void) {
    log_info("Hello %s, the answer is %d", "log.c", 42);
    log_warn("This is a warning with a float: %.2f", 3.14);
    return 0;
}