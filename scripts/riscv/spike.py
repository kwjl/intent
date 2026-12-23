"""Run Sail and standalone Spike with TinyChip's all-zero register reset."""
import json
import os
import re
import struct
import subprocess
from itertools import zip_longest
from pathlib import Path

from factory import ENCODINGS
from measure import SRC, START, digest, elf, require, run, sha, trace_id

SPIKE = SRC.parents[1] / ".dev/rv/spike/spike"
REVISION = "df96bd60098cdc0a14413e07d33ea15ed4fd2b9a"
SETUP = "Run bash scripts/riscv/setup-spike.sh"
COMMIT = re.compile(r"core\s+0: 3 (0x[0-9a-f]{16}) \((0x[0-9a-f]{8})\)"
                    r"(?: x(\d+)\s+(0x[0-9a-f]{16}))?")


def program(image):
    # Only run measure.elf images. Derive the stop count from the actual ELF,
    # so a truncated oracle cannot authorize a prefix of the program.
    offset = len(elf([]))
    size = len(image) - offset
    require(4 <= size <= 1024 and size % 4 == 0, "Expected 1–256 words in program.elf")
    words = struct.unpack_from(f"<{size // 4}I", image, offset)
    require(image == elf(words), "Unexpected program.elf header or load segment")
    for n, word in enumerate(words):
        require(any(word & mask == match for mask, match in ENCODINGS.values()),
                f"Unsupported instruction at word {n}: {word:08x}")
    return words


def design_oracle(words):
    """Return measure.oracle rows for a design, leaving the frozen study unchanged."""
    # Sail 0.17.1 puts the device tree address in x11 even without a DTB.
    # Set it before execution so the very first instruction sees TinyChip reset.
    image = elf(words)
    program(image)
    Path("program.elf").write_bytes(image)
    config = {"memory": {"dtb_address": {"len": 64, "value": "0x0"}}}
    Path("zero.json").write_text(json.dumps(config) + "\n")
    output = run(["sail_riscv_sim", "--config-override", "zero.json",
                  "--stop-at-pc", hex(START + 4 * len(words)), "--inst-limit", str(len(words) + 1),
                  "--trace-instr", "--trace-reg", "program.elf"], "program.sail")
    rows = []
    for line in output.splitlines():
        inst = re.match(r"^\[(\d+)\] \[M\]: (0x[\da-fA-F]+) \((0x[\da-fA-F]+)\)", line)
        write = re.fullmatch(r"x(\d+) <- (0x[\da-fA-F]+)", line)
        if inst:
            n, pc, word = (int(v, 0) for v in inst.groups())
            require(n == len(rows) and n < len(words) and pc == START + 4 * n and
                    word == words[n], f"Unexpected Sail fetch at retirement {len(rows)}")
            rd = (word >> 7) & 31
            rows.append([pc, word, rd, None if rd else 0])
        elif write:
            rd, value = (int(v, 0) for v in write.groups())
            require(rows and rows[-1][2:] == [rd, None], "Unexpected Sail register write")
            rows[-1][-1] = value
    require(len(rows) == len(words) and all(r[-1] is not None for r in rows), "Sail incomplete")
    return rows


def retirements(output):
    rows = []
    for line in output.splitlines():
        # The bare ELF has no host mailbox. Keep Spike's warning and -l
        # disassembly in the log, but use only --log-commits for comparison.
        if (line.startswith("warning: tohost and fromhost symbols not in ELF") or
                re.match(r"core\s+0: 0x[0-9a-f]{16} \(0x[0-9a-f]{8}\) ", line)):
            continue
        match = COMMIT.fullmatch(line)
        require(match, f"Unexpected Spike output at retirement {len(rows)}: {line}")
        pc, word, rd, data = (int(v, 0) for v in match.groups("0"))
        # Spike omits x0 writes. A missing write to any other rd is a failure.
        require(rd == (word >> 7) & 31 and (rd or match[3] is None),
                f"Unexpected Spike write at retirement {len(rows)}")
        rows.append([pc, word, rd, data])
    return rows


def verify(expected):
    """Run in the design directory. Keep the raw log and receipt even on failure."""
    log = Path("spike.log")
    output = Path("spike.json")
    output.unlink(missing_ok=True)
    log.write_text("")
    report = dict(matched=False, revision=REVISION)
    try:
        image = Path("program.elf").read_bytes()
        report["elf"] = sha(image)
        words = program(image)
        require(isinstance(expected, list) and 1 <= len(expected) <= 256 and
                all(isinstance(row, list) and len(row) == 4 and
                    all(type(v) is int for v in row) for row in expected),
                "Expected 1–256 Sail rows of four integers")
        receipt = SPIKE.with_name("build.txt")
        require(SPIKE.is_file() and os.access(SPIKE, os.X_OK) and receipt.is_file(),
                f"Missing local Spike. {SETUP}")
        report["binary"] = digest(SPIKE)
        require(receipt.read_text().split() == [REVISION, report["binary"]],
                f"Spike revision or executable changed. {SETUP}")
        # --disable-dtb skips the boot ROM and starts at e_entry with zeroed
        # registers. Spike requires page alignment even for the 1 KiB program.
        cmd = [str(SPIKE), "-p1", "--isa=rv64i", "--priv=m", "--disable-dtb",
               f"-m{START:#x}:4096", "-l", "--log-commits", f"--instructions={len(words)}",
               "program.elf"]
        report.update(version="1.1.1-dev", command=cmd)
        with log.open("w") as out:
            subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, check=True, timeout=30)
        rows = retirements(log.read_text())
        report.update(retired=len(rows), trace=trace_id(rows))
        for n, (want, got) in enumerate(zip_longest(expected, rows)):
            if want != got:
                report["difference"] = dict(order=n, sail=want and list(map(hex, want)),
                                            spike=got and list(map(hex, got)))
                raise ValueError(f"Spike mismatch at retirement {n}. See spike.json")
        require(len(rows) == len(words), "Incomplete Spike execution")
        require(all(row[:2] == [START + 4 * n, words[n]] for n, row in enumerate(rows)),
                "Spike fetch differs from program.elf")
        require(digest("program.elf") == report["elf"], "program.elf changed during Spike execution")
        report["matched"] = True
        return report
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        if not log.stat().st_size:
            log.write_text(f"Verification failed: {exc}\n")
        raise
    finally:
        report["log"] = digest(log)
        output.write_text(json.dumps(report, indent=2) + "\n")
