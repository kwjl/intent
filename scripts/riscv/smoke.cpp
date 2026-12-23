#include "VTinySmoke.h"
#include <iostream>

int main() {
    VTinySmoke dut;
    auto tick = [&]() {
        dut.clock = 0; dut.eval();
        dut.clock = 1; dut.eval();
    };
    dut.reset = 1;
    tick();
    dut.reset = 0;
    for (int n = 1; n <= 256 + 4096; ++n) {
        tick();
        if (dut.failed) return 1;
        if (dut.passed) {
            std::cout << n << "\n";
            return 0;
        }
    }
    return 2;
}
