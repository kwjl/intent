#include "VTinyChip.h"
#include <cstdint>
#include <iostream>
#include <vector>

// Sample immediately before the retiring edge. A trailing illegal word checks
// that the core stops without committing an extra instruction.
int main() {
    VTinyChip dut;
    std::vector<uint32_t> words;
    uint32_t inst;
    while (std::cin >> std::hex >> inst) words.push_back(inst);
    if (words.empty() || words.size() > 256 || !std::cin.eof()) return 2;
    auto edge = [&]() {
        dut.clock = 1;
        dut.eval();
        dut.clock = 0;
        dut.eval();
    };
    dut.clock = 0;
    dut.reset = 1;
    dut.load = 1;
    for (unsigned i = 0; i < 256; ++i) {
        dut.index = i;
        dut.word = i < words.size() ? words[i] : 0;
        dut.eval();
        if (dut.retire || dut.fault) return 3;
        edge();
    }
    dut.reset = 0;
    dut.load = 0;
    unsigned count = 0;
    for (unsigned cycle = 1; cycle <= 2 * (words.size() + 1); ++cycle) {
        dut.eval();
        if (dut.fault)
            return !dut.retire && count == words.size() &&
                dut.pc == 0x80000000ULL + 4 * count && dut.insn == 0 ? 0 : 4;
        if (dut.retire) {
            std::cout << cycle << " " << dut.pc << " " << dut.insn << " "
                      << unsigned(dut.rd) << " " << dut.data << "\n";
            ++count;
        }
        edge();
    }
    return 5;
}
