// Independent offline reviewer. No subprocesses, network requests or paths from the packet.
import { strict as assert } from "node:assert";
import { createHash, createPublicKey, sign } from "node:crypto";
import { readFileSync, statSync } from "node:fs";

const [file, action, expected, privateKey] = process.argv.slice(2);
assert(
  file && statSync(file).size < 2 ** 21,
  "Expected a local handoff JSON under 2 MiB",
);
const packet = JSON.parse(readFileSync(file, "utf8"));
assert.equal(packet.schema, "intent.riscv.handoff.v1");
const { snapshot: s, id } = packet.proposal;
assert.equal(createHash("sha256").update(JSON.stringify(s)).digest("hex"), id);
if (s.schema === "intent.riscv.cycle-review.v1") {
  // The reviewer builds locally first. Never use a path supplied by the packet.
  const local = JSON.parse(
    readFileSync(new URL("../../.dev/rv/report.json", import.meta.url), "utf8"),
  );
  const frozen = JSON.parse(
    readFileSync(
      new URL(
        "../../packages/cloudlands-fe/src/features/riscv/cycles.json",
        import.meta.url,
      ),
      "utf8",
    ),
  );
  assert.deepEqual(local, frozen, "Local replay differs from the frozen run");
  assert.deepEqual(packet.report, local);
  for (const file of [
    "Tiny.scala",
    "sim.cpp",
    "measure.py",
    "check.sh",
    "extract.py",
    "transition.py",
    "Unit.lean",
    "Chip.lean",
    "Audit.lean",
  ]) {
    const input = readFileSync(
      new URL("../../scripts/riscv/" + file, import.meta.url),
    );
    assert.equal(
      createHash("sha256").update(input).digest("hex"),
      local.inputs[file],
      "Changed since replay: " + file,
    );
  }
  assert.deepEqual(local.transitions, {
    fetch: 105,
    fused: 103,
    badpc: "counterexample",
  });
  assert.equal(
    s.evidence,
    createHash("sha256").update(JSON.stringify(local)).digest("hex"),
  );
  assert.equal(s.scope, "draft-only");
  assert.equal(
    s.goal,
    "fewer cycles on every image, all retirements identical to Sail",
  );
  assert.equal(s.parent, "fetch");
  assert.equal(s.selected, "fused");
  assert.equal(packet.config, "TinyChip");
  assert.equal(packet.rollback, s.parent);
  assert.deepEqual(
    local.tests.map((t) => t.name),
    ["edges", "chain", "heldout"],
  );
  for (const t of local.tests) {
    assert.equal(t.fetch.trace, t.sail);
    assert.equal(t.fused.trace, t.sail);
    assert(t.fused.cycles < t.fetch.cycles && t.fused.cycles === t.retired);
  }
  assert.notEqual(local.tests[0].mutant.trace, local.tests[0].sail);
  assert.equal(local.tests[0].mutant.difference.order, 0);
  assert.equal(Object.keys(local.proofs).length, 10);
  for (const list of Object.values(local.proofs)) {
    assert(
      list.every((a) =>
        ["propext", "Quot.sound", "Classical.choice"].includes(a),
      ),
    );
  }
  console.log(
    JSON.stringify(
      {
        id,
        ...s,
        tests: local.tests.map((t) => [t.name, t.fetch.cycles, t.fused.cycles]),
      },
      null,
      2,
    ),
  );
} else {
  reviewMap();
}

function reviewMap() {
  assert.equal(s.schema, "intent.riscv.map-review.v1");
  assert.equal(s.scope, "draft-only");
  assert.equal(s.oracle, "aligned-4k-u64-disjoint-v1");
  assert.equal(s.goal, "first free higher page");
  for (const field of [
    "config",
    "run",
    "revision",
    "example",
    "build",
    "seed",
  ]) {
    assert.equal(s[field], packet[field]);
  }
  assert(s.devices.length > 0 && s.devices.length <= 64);
  assert.equal(new Set(s.devices.map((d) => d.name)).size, s.devices.length);
  const moved = s.devices.find((d) => d.name === s.movable);
  assert.equal(moved.base, packet.rollback);
  assert.equal(s.attempts.length, 8);

  const page = 4096n;
  const max = 2n ** 64n - 1n;
  // Use inclusive intervals sorted by start to independently check the browser's pairwise tests.
  function inspect(base) {
    const ranges = s.devices
      .map((d) => {
        assert(
          /^0x[0-9a-f]{1,16}$/.test(d.base) &&
            /^0x[0-9a-f]{1,16}$/.test(d.size),
        );
        const start = d === moved ? base : BigInt(d.base);
        const size = BigInt(d.size);
        assert(size > 0n);
        return [start, start + size - 1n];
      })
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    if (ranges.some(([, end]) => end > max)) return "range";
    if (base % page) return "alignment";
    if (ranges.some(([start], i) => i > 0 && ranges[i - 1][1] >= start))
      return "overlap";
    return "clear";
  }

  const original = BigInt(moved.base);
  assert.equal(inspect(original), s.baseline);
  assert(
    ["alignment", "overlap"].includes(s.baseline),
    "Parent must need improvement",
  );
  const replay = Array.from({ length: 8 }, (_, i) => {
    const start = original - (original % page) + BigInt(i + 1) * page;
    return {
      step: i + 1,
      base: "0x" + start.toString(16),
      result: inspect(start),
    };
  });
  assert.deepEqual(
    replay,
    [...s.attempts].sort((a, b) => a.step - b.step),
  );
  assert(s.selected && s.selected.result === "clear");
  assert.deepEqual(
    s.selected,
    replay.find((row) => row.result === "clear"),
  );
  console.log(
    JSON.stringify(
      {
        id,
        example: s.example,
        config: s.config,
        run: s.run,
        evidence: s.evidence,
        reviewer: s.reviewer,
        devices: s.devices,
        device: s.movable,
        from: moved.base,
        to: s.selected.base,
        scope: s.scope,
      },
      null,
      2,
    ),
  );
}
if (action) {
  assert(
    action === "--approve" && expected === id && privateKey,
    "Specify --approve DIGEST KEY.pem",
  );
  const key = readFileSync(privateKey);
  const pub = createPublicKey(key);
  assert.equal(pub.asymmetricKeyType, "ed25519");
  assert.equal(
    pub.export({ type: "spki", format: "der" }).toString("base64"),
    s.reviewer,
  );
  console.log(sign(null, Buffer.from(id), key).toString("base64"));
}
