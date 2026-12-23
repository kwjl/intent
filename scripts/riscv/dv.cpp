#include "VTinyChip.h"
#include "verilated_vcd_c.h"
#include <cstdio>
#include <fstream>
#include <vector>

// Samples and the VCD share the same timebase, with 2 ticks per active cycle.
// Sample the retirement ports before each rising edge, including the final fault.
int main() {
    std::ifstream image("program.hex");
    std::vector<unsigned> words;
    unsigned word;
    while (image >> std::hex >> word) words.push_back(word);
    if (!image.eof() || words.empty() || words.size() > 256) return 2;

    Verilated::traceEverOn(true);
    VTinyChip dut;
    VerilatedVcdC trace;
    dut.trace(&trace, 99);
    dut.reset = 1;
    dut.load = 1;
    for (unsigned i = 0; i < 256; ++i) {
        dut.index = i;
        dut.word = i < words.size() ? words[i] : 0;
        dut.clock = 0;
        dut.eval();
        if (dut.retire || dut.fault) return 3;
        dut.clock = 1;
        dut.eval();
    }
    dut.reset = 0;
    dut.load = 0;
    trace.open("waves.vcd");
    int result = 5;
    for (unsigned cycle = 1; cycle <= 4096; ++cycle) {
        dut.clock = 0;
        dut.eval();
        trace.dump(2 * cycle);
        std::printf("%u %016llx %08x %u %016llx %u %u\n", cycle,
                    (unsigned long long)dut.pc, dut.insn, unsigned(dut.rd),
                    (unsigned long long)dut.data, unsigned(dut.retire), unsigned(dut.fault));
        dut.clock = 1;
        bool stop = dut.fault;
        dut.eval();
        trace.dump(2 * cycle + 1);
        if (stop) {
            result = 0;
            break;
        }
    }
    dut.final();
    trace.close();
    return result;
}
