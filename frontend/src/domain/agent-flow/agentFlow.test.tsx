import React from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AgentFlowView } from './AgentFlowView';
import { EDGES, NODES, SCENARIOS, computeLadder, resolvePath, type FlowStep } from './flowModel';

const edgeById = new Map(EDGES.map((e) => [e.id, e]));

/** Every walkable path through a scenario, following each choice option. */
function allPaths(steps: FlowStep[]): FlowStep[][] {
  const out: FlowStep[][] = [];
  const walk = (decisions: string[]) => {
    const res = resolvePath(steps, decisions);
    if (res.openChoiceAt === null) {
      out.push(res.steps);
      return;
    }
    for (const o of res.steps[res.openChoiceAt].choice!.options) walk([...decisions, o.id]);
  };
  walk([]);
  return out;
}

describe('agent flow model', () => {
  it('every edge connects two known nodes', () => {
    for (const e of EDGES) {
      expect(NODES[e.from], e.id).toBeDefined();
      expect(NODES[e.to], e.id).toBeDefined();
    }
  });

  it('every scenario step arrives over an edge that ends at its node', () => {
    for (const sc of SCENARIOS) {
      for (const path of allPaths(sc.steps)) {
        path.forEach((step, i) => {
          if (i === 0) return;
          expect(step.edges.length, `${sc.id} step ${i + 1}`).toBeGreaterThan(0);
          for (const id of step.edges) {
            const edge = edgeById.get(id);
            expect(edge, `${sc.id}: unknown edge ${id}`).toBeDefined();
            expect(edge!.to, `${sc.id} step ${i + 1} edge ${id}`).toBe(step.node);
          }
        });
      }
    }
  });

  it('resolvePath stops at an unanswered choice and follows the chosen branch', () => {
    const realloc = SCENARIOS.find((s) => s.id === 'realloc')!;
    const open = resolvePath(realloc.steps, []);
    expect(open.openChoiceAt).toBe(open.steps.length - 1);
    expect(open.steps[open.openChoiceAt!].node).toBe('gate');

    const rejected = resolvePath(realloc.steps, ['reject']);
    expect(rejected.steps.map((s) => s.node)).toContain('full');
    expect(rejected.steps.map((s) => s.node)).not.toContain('stock');

    const confirmed = resolvePath(realloc.steps, ['approve', 'confirm']);
    expect(confirmed.openChoiceAt).toBeNull();
    expect(confirmed.steps.at(-1)!.node).toBe('final');
  });

  it('every completed path ends at a promise, a re-run or a planner exception', () => {
    for (const sc of SCENARIOS) {
      for (const path of allPaths(sc.steps)) {
        expect(['final', 'orders', 'flag'], sc.id).toContain(path.at(-1)!.node);
      }
    }
  });
});

describe('allocation ladder playground', () => {
  it('splits the AAA order into a build lot and a purchase lot', () => {
    const r = computeLadder({ qty: 50000, freeFg: 0, donorFg: 0, freeRmBuildable: 25000, donorRmBuildable: 0 });
    expect(r.route).toBe('partial_material');
    expect(r.steps.find((s) => s.step === 'L3')!.qty).toBe(25000);
    expect(r.steps.find((s) => s.step === 'L5')!.qty).toBe(25000);
  });

  it('never takes more than the order needs and conserves quantity', () => {
    const r = computeLadder({ qty: 1000, freeFg: 400, donorFg: 300, freeRmBuildable: 5000, donorRmBuildable: 5000 });
    expect(r.steps.map((s) => s.qty)).toEqual([400, 300, 300, 0, 0]);
    expect(r.steps.reduce((a, s) => a + s.qty, 0)).toBe(1000);
  });

  it('reports a pause for the planner whenever L2 or L4 is used', () => {
    expect(computeLadder({ qty: 100, freeFg: 0, donorFg: 0, freeRmBuildable: 0, donorRmBuildable: 100 }).route).toBe('allocated_pending_approval');
    expect(computeLadder({ qty: 100, freeFg: 100, donorFg: 50, freeRmBuildable: 0, donorRmBuildable: 0 }).route).toBe('stock_available');
    expect(computeLadder({ qty: 100, freeFg: 0, donorFg: 0, freeRmBuildable: 0, donorRmBuildable: 0 }).route).toBe('no_material');
  });

  it('treats negative or invalid input as zero', () => {
    const r = computeLadder({ qty: -5, freeFg: Number.NaN, donorFg: 0, freeRmBuildable: 0, donorRmBuildable: 0 });
    expect(r.route).toBe('none');
    expect(r.steps.every((s) => s.qty === 0)).toBe(true);
  });
});

describe('AgentFlowView', () => {
  it('renders the first scenario step, the diagram and the ladder playground', () => {
    const html = renderToStaticMarkup(<AgentFlowView />);
    expect(html).toContain('Order-to-delivery agent flow');
    expect(html).toContain('Step 1 of');
    expect(html).toContain('Inventory agent');
    expect(html).toContain('allocation ladder');
    expect(html).toContain('illustrative data');
  });
});
