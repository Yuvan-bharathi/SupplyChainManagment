"""Align supply_chain_agent_data to Decision Baseline v1.2.1.
Deterministic (seed 1211). Every new row is derived from existing rows; only human response delays are sampled.
Usage: python3 align_v121.py <input_dir> <output_dir>"""
import sys, os, json, hashlib, glob
import numpy as np, pandas as pd

SRC, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(1211)
T = {os.path.basename(f)[:-4]: pd.read_csv(f, low_memory=False, keep_default_na=True) for f in glob.glob(f'{SRC}/*.csv')}
D = lambda v: pd.to_datetime(v)
FMT = '%Y-%m-%d %H:%M:%S'
fmt = lambda ts: ts.strftime(FMT)
TEN = 'T001'
CUTOFF = pd.Timestamp('2026-11-30 17:30:00')
SEED_TS = '2025-12-01 00:05:00'
log = []

# ---------------------------------------------------------------- users: Buyer and Logistics Lead roles
new_users = [('USR-015', 'Lakshmi Narayanan', 'buyer', 'P01'), ('USR-016', 'Rohit Bansal', 'buyer', 'P02'),
             ('USR-017', 'Senthil Kumar', 'logistics_lead', 'P01'), ('USR-018', 'Aditi Joshi', 'logistics_lead', 'P02')]
u = T['users_and_roles']
for uid, name, role, pl in new_users:
    u.loc[len(u)] = {'user_id': uid, 'name': name, 'email': name.lower().replace(' ', '.') + '@gwcmobiles.example', 'role': role,
                     'is_active': True, 'tenant_id': TEN, 'plant_id': np.nan, 'created_at': SEED_TS, 'updated_at': SEED_TS}
    T['user_plants'].loc[len(T['user_plants'])] = {'user_id': uid, 'plant_id': pl, 'tenant_id': TEN, 'created_at': SEED_TS, 'updated_at': SEED_TS}
BUYER = {'P01': 'USR-015', 'P02': 'USR-016'}
LOGLEAD = {'P01': 'USR-017', 'P02': 'USR-018'}
ORDERDESK = {'P01': 'USR-013', 'P02': 'USR-014'}
ROLE = dict(zip(u.user_id, u.role))
log.append('Added Buyer (USR-015 P01, USR-016 P02) and Logistics Lead (USR-017 P01, USR-018 P02) users.')

# ---------------------------------------------------------------- helpers
ap = T['approval_requests'].copy()
ev = T['workflow_events'].copy()
wt = T['workflow_tasks']
wf = T['workflows']
om = T['outbound_messages']
next_ap = [int(ap.approval_id.str[4:].max())]
next_ev = [int(ev.event_id.str.extract(r'(\d+)')[0].astype(int).max())]
ev_prefix = ev.event_id.iloc[0].rsplit('-', 1)[0]
task_of = wt.groupby(['workflow_id', 'agent_id']).task_id.first().to_dict()
new_ap_rows, new_ev_rows = [], []

def delay(median_min, lo, hi):
    return pd.Timedelta(minutes=float(np.clip(rng.lognormal(np.log(median_min), 0.6), lo, hi)))

def add_event(wf_id, etype, payload, ts, plant):
    next_ev[0] += 1
    new_ev_rows.append({'event_id': f'{ev_prefix}-{next_ev[0]:06d}', 'workflow_id': wf_id, 'event_type': etype, 'payload': json.dumps(payload, separators=(',', ':')),
                        'timestamp': fmt(ts), 'tenant_id': TEN, 'plant_id': plant, 'created_at': fmt(ts), 'updated_at': fmt(ts)})

def add_approval(task_id, wf_id, approver, stype, sid, amount, level, reason, req, resp, plant):
    next_ap[0] += 1
    aid = f'APR-{next_ap[0]:06d}'
    esc = fmt(req + pd.Timedelta(hours=16)) if resp > req + pd.Timedelta(hours=16) else np.nan
    new_ap_rows.append({'approval_id': aid, 'task_id': task_id, 'approver_user_id': approver, 'subject_type': stype, 'subject_id': sid,
                        'amount': amount, 'approval_level': level, 'status': 'approved', 'decision_reason': reason,
                        'requested_at': fmt(req), 'response_at': fmt(resp), 'due_at': fmt(req + pd.Timedelta(hours=24)), 'escalated_at': esc,
                        'tenant_id': TEN, 'plant_id': plant, 'created_at': fmt(req), 'updated_at': fmt(resp)})
    add_event(wf_id, 'approval_requested', {'approval_id': aid, 'type': stype}, req, plant)
    add_event(wf_id, 'approval_granted', {'approval_id': aid}, resp, plant)
    return aid


def enforce_chain(stype, sid):
    """Make each approval level start after the previous level is decided; move events with it."""
    ex_idx = ap.index[(ap.subject_type == stype) & (ap.subject_id == sid)].tolist()
    nw_idx = [k for k, r in enumerate(new_ap_rows) if r['subject_type'] == stype and r['subject_id'] == sid]
    rows = [('ex', k, ap.at[k, 'approval_level'], D(ap.at[k, 'requested_at']), D(ap.at[k, 'response_at']) if isinstance(ap.at[k, 'response_at'], str) else None) for k in ex_idx]
    rows += [('nw', k, new_ap_rows[k]['approval_level'], D(new_ap_rows[k]['requested_at']), D(new_ap_rows[k]['response_at'])) for k in nw_idx]
    rows.sort(key=lambda r: r[2])
    prev = None
    for src, k, lvl, req, resp in rows:
        if prev is not None and req < prev:
            dur = (resp - req) if resp is not None else pd.Timedelta(minutes=10)
            req2 = prev + pd.Timedelta(minutes=2); resp2 = req2 + max(dur, pd.Timedelta(minutes=5)) if resp is not None else None
            if src == 'ex':
                aid = ap.at[k, 'approval_id']
                ap.at[k, 'requested_at'] = fmt(req2); ap.at[k, 'created_at'] = fmt(req2); ap.at[k, 'due_at'] = fmt(req2 + pd.Timedelta(hours=24))
                if resp2 is not None: ap.at[k, 'response_at'] = fmt(resp2); ap.at[k, 'updated_at'] = fmt(resp2)
                ap.at[k, 'escalated_at'] = fmt(req2 + pd.Timedelta(hours=16)) if (resp2 is not None and resp2 > req2 + pd.Timedelta(hours=16)) else np.nan
                pay = ev.payload.astype(str).str.contains(aid, regex=False)
                ev.loc[pay & (ev.event_type == 'approval_requested'), ['timestamp', 'created_at', 'updated_at']] = fmt(req2)
                if resp2 is not None:
                    ev.loc[pay & ev.event_type.isin(['approval_granted', 'approval_rejected']), ['timestamp', 'created_at', 'updated_at']] = fmt(resp2)
            req, resp = req2, resp2
        prev = resp if resp is not None else req
    return prev

def redistribute(stype, sid, start, end):
    """Lay an approval chain evenly, in level order, inside [start, end]; move events with it."""
    ex_idx = ap.index[(ap.subject_type == stype) & (ap.subject_id == sid)].tolist()
    nw_idx = [k for k, r in enumerate(new_ap_rows) if r['subject_type'] == stype and r['subject_id'] == sid]
    rows = [('ex', k, ap.at[k, 'approval_level']) for k in ex_idx] + [('nw', k, new_ap_rows[k]['approval_level']) for k in nw_idx]
    rows.sort(key=lambda r: r[2])
    slot = (end - start) / len(rows)
    for n, (src, k, lvl) in enumerate(rows):
        req = start + slot * n; resp = req + slot * 0.8
        if src == 'nw':
            r = new_ap_rows[k]; aid = r['approval_id']
            r.update({'requested_at': fmt(req), 'response_at': fmt(resp), 'created_at': fmt(req), 'updated_at': fmt(resp), 'due_at': fmt(req + pd.Timedelta(hours=24)), 'escalated_at': np.nan})
            for e in new_ev_rows:
                if aid in e['payload']:
                    t = req if e['event_type'] == 'approval_requested' else resp
                    e.update({'timestamp': fmt(t), 'created_at': fmt(t), 'updated_at': fmt(t)})
        else:
            aid = ap.at[k, 'approval_id']
            ap.at[k, 'requested_at'] = fmt(req); ap.at[k, 'created_at'] = fmt(req); ap.at[k, 'response_at'] = fmt(resp); ap.at[k, 'updated_at'] = fmt(resp)
            ap.at[k, 'due_at'] = fmt(req + pd.Timedelta(hours=24)); ap.at[k, 'escalated_at'] = np.nan
            pay = ev.payload.astype(str).str.contains(aid, regex=False)
            ev.loc[pay & (ev.event_type == 'approval_requested'), ['timestamp', 'created_at', 'updated_at']] = fmt(req)
            ev.loc[pay & ev.event_type.isin(['approval_granted', 'approval_rejected']), ['timestamp', 'created_at', 'updated_at']] = fmt(resp)
    return start + slot * (len(rows) - 1) + slot * 0.8

def bump_levels(mask):
    ap.loc[mask, 'approval_level'] = ap.loc[mask, 'approval_level'].map({'L1': 'L2', 'L2': 'L3', 'L3': 'L4'})

rate = dict(zip(T['currencies'].currency_code, T['currencies'].rate_to_inr))

# ---------------------------------------------------------------- 1. awards: Buyer decides, agent recommends
po = T['purchase_orders']
pol = T['purchase_order_lines']
aw = T['award_decisions']
poi = om[om.message_type == 'po_issue'].copy()
poi['po_id'] = poi.subject.str.extract(r'(PO-\d+)')[0]
po_wf = dict(zip(poi.po_id, poi.workflow_id))
lastq = T['supplier_quotes'].groupby('rfq_id').created_at.max()
po_by_rfq = po.dropna(subset=['rfq_id']).groupby('rfq_id').po_id.first()
po_created = dict(zip(po.po_id, D(po.created_at)))
aw_final = {}
award_window_end = {}
for i, a in aw.iterrows():
    rfq = a.rfq_id; plant = a.plant_id
    p = po_by_rfq.get(rfq)
    wf_id = po_wf.get(p) if p is not None else None
    if wf_id is None:   # award without PO: attach to the RFQ agent task that created it
        wf_id = wf.loc[wf.workflow_id.isin(wt[wt.task_id.isin(ap[ap.subject_id == a.award_id].task_id)].workflow_id), 'workflow_id']
        wf_id = wf_id.iloc[0] if len(wf_id) else wt[wt.agent_id == 'A-RFQ'].workflow_id.iloc[0]
    task = task_of.get((wf_id, 'A-RFQ'))
    start = D(lastq.get(rfq, a.created_at)) + pd.Timedelta(minutes=5)
    hard_end = (po_created[p] - pd.Timedelta(minutes=25)) if p is not None else D(a.created_at) + pd.Timedelta(hours=8)
    existing = ap[(ap.subject_type == 'award_decision') & (ap.subject_id == a.award_id)].sort_values('requested_at')
    if len(existing):
        hard_end = min(hard_end, D(existing.requested_at.iloc[0]) - pd.Timedelta(minutes=2))
    resp = min(start + delay(30, 5, 90), hard_end)
    req = max(start, resp - delay(20, 3, 60))
    if resp <= req:
        resp = req + pd.Timedelta(minutes=2)
    qty = pol[pol.po_id == p].quantity.sum() if p is not None else np.nan
    amt = round(po.set_index('po_id').total_cost.get(p, np.nan) * rate.get(po.set_index('po_id').currency_code.get(p, 'INR'), 1), 2) if p is not None else a.get('amount', np.nan)
    bump_levels((ap.subject_type == 'award_decision') & (ap.subject_id == a.award_id))
    aid = add_approval(task, wf_id, BUYER[plant], 'award_decision', a.award_id, amt, 'L1',
                       'Buyer approved supplier award: exact BOM material, landed cost and lead time checked', req, resp, plant)
    enforce_chain('award_decision', a.award_id)
    existing = ap[(ap.subject_type == 'award_decision') & (ap.subject_id == a.award_id)]
    final_resp, final_by = resp, BUYER[plant]
    if len(existing):
        final_resp = D(existing.response_at).max(); final_by = existing.sort_values('response_at').approver_user_id.iloc[-1]
    aw.loc[i, 'recommended_by'] = 'A-RFQ'
    aw.loc[i, 'recommended_at'] = fmt(req)
    aw.loc[i, 'decided_by'] = final_by
    aw.loc[i, 'decided_at'] = fmt(final_resp)
    aw.loc[i, 'awarded_quantity'] = qty
    aw.loc[i, 'created_at'] = fmt(req); aw.loc[i, 'updated_at'] = fmt(final_resp)
    award_window_end[rfq] = final_resp
log.append(f'award_decisions: decided_by is now a human approver for all {len(aw)} awards; RFQ Agent kept as recommended_by; added awarded_quantity.')

# ---------------------------------------------------------------- 2. every PO: Buyer approval before ERP issue
wf_start = dict(zip(wf.workflow_id, D(wf.started_at)))
po_final = {}
po_late = []
redistributed = []
for i, p in po.iterrows():
    plant = p.plant_id; wf_id = po_wf[p.po_id]; task = task_of.get((wf_id, 'A-RFQ'))
    created = D(p.created_at)
    existing = ap[(ap.subject_type == 'purchase_order') & (ap.subject_id == p.po_id)].sort_values('requested_at')
    end = created - pd.Timedelta(minutes=2)
    if len(existing):
        end = min(end, D(existing.requested_at.iloc[0]) - pd.Timedelta(minutes=2))
    floor = award_window_end.get(p.rfq_id, wf_start[wf_id] + pd.Timedelta(minutes=30)) + pd.Timedelta(minutes=2)
    resp = end
    req = max(floor, resp - delay(90, 10, 300))
    if resp <= req:
        req = floor; resp = req + pd.Timedelta(minutes=2)
    amt = round(p.total_cost * rate.get(p.currency_code, 1), 2)
    bump_levels((ap.subject_type == 'purchase_order') & (ap.subject_id == p.po_id))
    aid = add_approval(task, wf_id, BUYER[plant], 'purchase_order', p.po_id, amt, 'L1',
                       'Buyer approved draft PO: supplier, quantity, price and delivery date checked', req, resp, plant)
    last_dec = enforce_chain('purchase_order', p.po_id)
    if last_dec >= created:
        redistributed.append(p.po_id)
        last_dec = redistribute('purchase_order', p.po_id, max(floor, wf_start[wf_id] + pd.Timedelta(minutes=10)), created - pd.Timedelta(minutes=2))
    if last_dec >= created:
        po_late.append(p.po_id)
    existing = ap[(ap.subject_type == 'purchase_order') & (ap.subject_id == p.po_id)].sort_values('requested_at')
    if len(existing):
        last = existing.sort_values('response_at').iloc[-1]
        po_final[p.po_id] = (last.approval_id, last.approver_user_id)
    else:
        po_final[p.po_id] = (aid, BUYER[plant])
    po.loc[i, 'approval_id'] = po_final[p.po_id][0]
m = om.message_type == 'po_issue'
om.loc[m, 'approved_by'] = om.loc[m, 'subject'].str.extract(r'(PO-\d+)')[0].map(lambda x: po_final[x][1])
assert not po_late, f'POs whose final approval is not before creation: {po_late[:5]}'
log.append(f'purchase_orders: every one of {len(po)} POs now has a Buyer approval (L1) before ERP issue; existing DoA approvals moved to L2-L4; po_issue messages carry the final human approver. {len(redistributed)} PO approval chains whose original DoA approvals were requested before their workflow started were re-timed in level order inside the workflow window.')

# ---------------------------------------------------------------- 3. customer commitments: human approval before promise reply
co = T['customer_orders']; osh = T['order_status_history']; pc = T['promise_checks']
wf_order = wf.dropna(subset=['order_id']).set_index('order_id').workflow_id.to_dict()
first_pc = pc.groupby('order_id').created_at.min()
shift_log = 0
for i, o in co.iterrows():
    oid, plant = o.order_id, o.plant_id; wf_id = wf_order[oid]; task = task_of.get((wf_id, 'A-ORD'))
    req = D(first_pc[oid]) + pd.Timedelta(minutes=1)
    resp = req + delay(45, 10, 240)
    ex_op = ap[(ap.subject_type == 'order_promise') & (ap.subject_id == oid)]
    if len(ex_op):
        end = D(ex_op.requested_at).min() - pd.Timedelta(minutes=2)
        if end > req + pd.Timedelta(minutes=3):
            resp = min(resp, end)
    bump_levels((ap.subject_type == 'order_promise') & (ap.subject_id == oid))
    aid = add_approval(task, wf_id, ORDERDESK[plant], 'order_promise', oid, o.total_amount, 'L1',
                       'Order desk approved delivery-date commitment against the feasibility plan', req, resp, plant)
    enforce_chain('order_promise', oid)
    pre = ap[(ap.subject_id == oid) & ap.subject_type.isin(['order_promise', 'discount_exception', 'credit_hold'])]
    gate = max([resp] + list(D(pre.response_at))) + pd.Timedelta(minutes=2)
    final_by = ORDERDESK[plant]
    op = pre[pre.subject_type == 'order_promise']
    if len(op):
        final_by = op.sort_values('response_at').approver_user_id.iloc[-1]
    # move the promise reply, its event and the 'promised' status after the gate
    mm = (om.workflow_id == wf_id) & (om.message_type == 'promise_reply')
    old = D(om.loc[mm, 'sent_at'].iloc[0])
    if gate > old:
        om.loc[mm, ['sent_at', 'created_at', 'updated_at']] = fmt(gate)
        me = (ev.workflow_id == wf_id) & (ev.event_type == 'promise_sent')
        ev.loc[me, ['timestamp', 'created_at', 'updated_at']] = fmt(gate)
        ms = (osh.order_id == oid) & (osh.to_status.isin(['promised']))
        osh.loc[ms, ['changed_at', 'created_at', 'updated_at']] = fmt(gate)
        shift_log += 1
    om.loc[mm, 'approved_by'] = final_by
    mc = (om.workflow_id == wf_id) & (om.message_type == 'order_confirmation')
    if mc.any():
        om.loc[mc, 'approved_by'] = final_by
        conf = D(om.loc[mc, 'sent_at'].iloc[0])
        if conf <= gate:   # keep confirmation after the promise
            newc = gate + pd.Timedelta(minutes=30)
            om.loc[mc, ['sent_at', 'created_at', 'updated_at']] = fmt(newc)
            ev.loc[(ev.workflow_id == wf_id) & (ev.event_type == 'order_confirmed'), ['timestamp', 'created_at', 'updated_at']] = fmt(newc)
            osh.loc[(osh.order_id == oid) & (osh.to_status == 'confirmed'), ['changed_at', 'created_at', 'updated_at']] = fmt(newc)
log.append(f'customer commitments: every order now has an order-desk approval (L1) before the promise reply; {shift_log} promise replies moved later so no commitment precedes its approvals.')

# ---------------------------------------------------------------- 4. truck booking: Logistics Lead approval
sh = T['shipments']
booked = ev[ev.event_type == 'dispatch_booked'].set_index('workflow_id').timestamp.to_dict()
for i, s in sh.iterrows():
    plant = s.plant_id; wf_id = wf_order[s.order_id]; task = task_of.get((wf_id, 'A-LOG'))
    b = D(booked[wf_id]); resp = b - pd.Timedelta(minutes=5); req = resp - delay(60, 10, 180)
    add_approval(task, wf_id, LOGLEAD[plant], 'shipment_booking', s.shipment_id, np.nan, 'L1',
                 'Logistics Lead approved carrier and truck booking', req, resp, plant)
log.append(f'shipments: every one of {len(sh)} truck bookings now has a Logistics Lead approval before booking.')

ap = pd.concat([ap, pd.DataFrame(new_ap_rows)], ignore_index=True)
ev = pd.concat([ev, pd.DataFrame(new_ev_rows)], ignore_index=True).sort_values(['timestamp', 'event_id']).reset_index(drop=True)

# ---------------------------------------------------------------- 5. approval steps, delegations, SLA, notifications
ap['_lvl'] = ap.approval_level.str[1:].astype(int)
steps = ap.sort_values(['subject_type', 'subject_id', '_lvl']).copy()
steps['sequence'] = steps.groupby(['subject_type', 'subject_id']).cumcount() + 1
T['approval_steps'] = pd.DataFrame({'approval_step_id': [f'APS-{k:06d}' for k in range(1, len(steps) + 1)], 'approval_id': steps.approval_id.values,
    'subject_type': steps.subject_type.values, 'subject_id': steps.subject_id.values, 'sequence': steps.sequence.values,
    'approval_level': steps.approval_level.values, 'approver_role': steps.approver_user_id.map(ROLE).values, 'approver_user_id': steps.approver_user_id.values,
    'status': steps.status.values, 'decided_at': steps.response_at.values, 'tenant_id': TEN, 'plant_id': steps.plant_id.values,
    'created_at': steps.requested_at.values, 'updated_at': steps.response_at.values})
ap = ap.drop(columns='_lvl')
T['approval_delegations'] = pd.DataFrame(columns=['delegation_id', 'delegator_user_id', 'delegate_user_id', 'scope', 'valid_from', 'valid_to', 'reason', 'status', 'tenant_id', 'plant_id', 'created_at', 'updated_at'])
sla_types = [('purchase_order', 'buyer', 'procurement_manager'), ('award_decision', 'buyer', 'procurement_manager'), ('order_promise', 'order_desk_executive', 'sales_manager'),
             ('shipment_booking', 'logistics_lead', 'plant_head'), ('credit_hold', 'finance_controller', 'plant_head'), ('discount_exception', 'sales_manager', 'plant_head')]
T['sla_policies'] = pd.DataFrame([{'sla_policy_id': f'SLA-{k:03d}', 'tenant_id': TEN, 'task_type': t, 'owner_role': o, 'target_hours': 24, 'warning_hours': 16,
    'escalation_role': e, 'calendar_id': 'CAL-STD', 'status': 'proposed_default_pending_owner_confirmation', 'plant_id': np.nan, 'created_at': SEED_TS, 'updated_at': SEED_TS}
    for k, (t, o, e) in enumerate(sla_types, 1)])
T['business_calendars'] = pd.DataFrame([{'calendar_id': 'CAL-STD', 'tenant_id': TEN, 'name': 'Standard plant calendar', 'working_days': 'Mon-Sat', 'work_start': '09:00', 'work_end': '18:00',
    'timezone': 'Asia/Kolkata', 'holiday_source': 'to be confirmed by plant HR', 'status': 'proposed_default_pending_owner_confirmation', 'plant_id': np.nan, 'created_at': SEED_TS, 'updated_at': SEED_TS}])
tm = ap.dropna(subset=['response_at'])
T['sla_timers'] = pd.DataFrame({'sla_timer_id': [f'SLT-{k:06d}' for k in range(1, len(tm) + 1)], 'approval_id': tm.approval_id.values,
    'workflow_id': tm.task_id.map(dict(zip(wt.task_id, wt.workflow_id))).values, 'task_id': tm.task_id.values, 'started_at': tm.requested_at.values, 'due_at': tm.due_at.values,
    'stopped_at': tm.response_at.values, 'breached': (D(tm.response_at) > D(tm.due_at)).values, 'tenant_id': TEN, 'plant_id': tm.plant_id.values,
    'created_at': tm.requested_at.values, 'updated_at': tm.response_at.values})
nt = []
for _, a in ap.iterrows():
    nt.append({'recipient_user_id': a.approver_user_id, 'channel': 'in_app', 'template': 'approval_requested', 'reference_type': 'approval', 'reference_id': a.approval_id,
               'status': 'acknowledged' if isinstance(a.response_at, str) else 'delivered', 'sent_at': a.requested_at, 'acknowledged_at': a.response_at, 'plant_id': a.plant_id})
for _, x in T['workflow_exceptions'].iterrows():
    nt.append({'recipient_user_id': x.resolved_by, 'channel': 'email', 'template': 'exception_' + x.exception_type, 'reference_type': 'exception', 'reference_id': x.exception_id,
               'status': 'acknowledged' if isinstance(x.resolved_at, str) else 'delivered', 'sent_at': x.created_at, 'acknowledged_at': x.resolved_at, 'plant_id': x.plant_id})
nt = pd.DataFrame(nt)
nt.insert(0, 'notification_id', [f'NTF-{k:06d}' for k in range(1, len(nt) + 1)])
nt['tenant_id'] = TEN; nt['created_at'] = nt.sent_at; nt['updated_at'] = nt.acknowledged_at.fillna(nt.sent_at)
T['notifications'] = nt
T['notification_preferences'] = pd.DataFrame([{'preference_id': f'NPF-{k:03d}', 'user_id': uid, 'normal_channels': 'in_app,email', 'critical_channels': 'in_app,email,sms',
    'digest': 'none', 'tenant_id': TEN, 'plant_id': np.nan, 'created_at': SEED_TS, 'updated_at': SEED_TS} for k, uid in enumerate(u.user_id, 1)])
log.append('Added approval_steps, approval_delegations (empty: none in period), sla_policies and business_calendars (proposed defaults, owner confirmation pending), sla_timers, notifications, notification_preferences.')

# ---------------------------------------------------------------- 6. BOM revision traceability
bom = T['bill_of_materials']; oi = T['customer_order_items']
ocreated = dict(zip(co.order_id, D(co.created_at)))
def active_bom(prod, when):
    b = bom[(bom.product_id == prod) & (D(bom.valid_from) <= when) & (bom.valid_to.isna() | (D(bom.valid_to.fillna('2100-01-01')) >= when))]
    return b.sort_values('valid_from').bom_id.iloc[-1]
oi['bom_id'] = [active_bom(p, ocreated[o]) for o, p in zip(oi.order_id, oi.product_id)]
bi = T['bom_items']
bom_mats = bi.groupby('bom_id').material_id.apply(set).to_dict()
res = T['stock_reservations']; stk = T['inventory_stock']
smat = dict(zip(stk.stock_id, stk.material_id))
items_by_order = oi.groupby('order_id')[['item_id', 'bom_id']].apply(lambda d: list(d.itertuples(index=False))).to_dict()
r_item, r_bom = [], []
for o, s in zip(res.order_id, res.stock_id):
    hit = [x for x in items_by_order.get(o, []) if smat[s] in bom_mats[x.bom_id]]
    r_item.append(hit[0].item_id if hit else np.nan); r_bom.append(hit[0].bom_id if hit else np.nan)
res['order_item_id'] = r_item; res['bom_id'] = r_bom
pc['bom_refs'] = pc.order_id.map(lambda o: json.dumps(sorted({x.bom_id for x in items_by_order.get(o, [])})))
wo = T['production_work_orders']
wo_check = wo.merge(oi[['order_id', 'bom_id']], on=['order_id', 'bom_id'], how='left', indicator=True)
log.append(f'BOM revision: bom_id added to customer_order_items (active revision at order date), stock_reservations (+order_item_id) and promise_checks (bom_refs). Work orders on an order line BOM: {(wo_check._merge == "both").sum()} of {len(wo)}.')

# ---------------------------------------------------------------- 7. stock buckets: allocated (hard) vs reserved (soft); damaged; safety stock to policy only
ostat = dict(zip(co.order_id, co.status))
res['reservation_type'] = np.where(res.order_id.map(ostat) == 'in_production', 'hard', 'soft')
hard = res[res.reservation_type == 'hard'].groupby('stock_id').quantity.sum()
soft = res[res.reservation_type == 'soft'].groupby('stock_id').quantity.sum()
tot = res.groupby('stock_id').quantity.sum()
old_alloc = stk.set_index('stock_id').allocated
extra = (old_alloc - tot.reindex(old_alloc.index).fillna(0)).clip(lower=0)
stk['allocated'] = (extra + hard.reindex(old_alloc.index).fillna(0)).values
stk['reserved'] = soft.reindex(old_alloc.index).fillna(0).values
stk['damaged_rejected'] = 0.0
stk = stk.drop(columns=['safety_stock'])
cols = list(stk.columns)
for c in ['reserved', 'damaged_rejected']:
    cols.remove(c)
cols[cols.index('allocated') + 1:cols.index('allocated') + 1] = ['reserved', 'damaged_rejected']
stk = stk[cols]
T['inventory_stock'] = stk
log.append('inventory_stock: allocated = hard allocations to orders in production; new reserved = soft holds for confirmed orders (no overlap); new damaged_rejected bucket (0: rejected lots are not received into stock); safety_stock removed (material_policies is the source).')

# ---------------------------------------------------------------- 8. fulfilment schedules and package links
sp = T['shipment_packages']
ship_order = dict(zip(sh.shipment_id, sh.order_id))
key = oi.set_index(['order_id', 'product_id']).item_id.to_dict()
sp['order_item_id'] = [key.get((ship_order[s], p)) for s, p in zip(sp.shipment_id, sp.product_id)]
fs = []
shipped = sp.groupby(['order_item_id', 'shipment_id']).quantity.sum().reset_index()
sh_i = sh.set_index('shipment_id')
for _, r in oi.iterrows():
    o = co.set_index('order_id').loc[r.order_id]
    rows = shipped[shipped.order_item_id == r.item_id]
    if len(rows):
        for _, x in rows.iterrows():
            st = 'delivered' if sh_i.loc[x.shipment_id, 'status'] == 'delivered' else 'in_transit'
            fs.append({'order_item_id': r.item_id, 'order_id': r.order_id, 'shipment_id': x.shipment_id, 'planned_quantity': x.quantity, 'requested_date': o.requested_date,
                       'approved_date': o.promised_date, 'status': st, 'plant_id': r.plant_id, 'created_at': r.created_at})
    else:
        st = 'cancelled' if o.status in ('cancelled', 'declined') else 'open'
        fs.append({'order_item_id': r.item_id, 'order_id': r.order_id, 'shipment_id': np.nan, 'planned_quantity': r.quantity, 'requested_date': o.requested_date,
                   'approved_date': o.promised_date, 'status': st, 'plant_id': r.plant_id, 'created_at': r.created_at})
fs = pd.DataFrame(fs)
fs.insert(0, 'schedule_id', [f'FSC-{k:06d}' for k in range(1, len(fs) + 1)])
fs['tenant_id'] = TEN; fs['updated_at'] = fs.created_at
T['order_fulfilment_schedules'] = fs
sp['schedule_id'] = sp.set_index(['order_item_id', 'shipment_id']).index.map(fs.dropna(subset=['shipment_id']).set_index(['order_item_id', 'shipment_id']).schedule_id.to_dict())
log.append(f'Added order_fulfilment_schedules ({len(fs)} lines); shipment_packages now link order_item_id and schedule_id.')

# ---------------------------------------------------------------- 9. returns (supplier) from rejected GRN lines
gl = T['grn_lines']; grn = T['goods_receipt_notes'].set_index('grn_id'); qc = T['qc_inspections']; dn = T['debit_note_drafts']
rej = gl[gl.qty_rejected > 0].merge(qc[['grn_line_id', 'defects', 'created_at']].rename(columns={'created_at': 'qc_at'}), on='grn_line_id', how='left') \
        .merge(dn[['grn_line_id', 'draft_id', 'status']].rename(columns={'status': 'dn_status'}), on='grn_line_id', how='left')
QE = {'P01': 'USR-011', 'P02': 'USR-012'}
rr, rl = [], []
for k, (g, d) in enumerate(rej.groupby('grn_id'), 1):
    rid = f'RET-{k:05d}'; plant = d.plant_id.iloc[0]; at = D(d.qc_at.max()) + pd.Timedelta(hours=1)
    closed = (d.dn_status == 'accepted').all()
    rr.append({'return_id': rid, 'return_type': 'supplier', 'grn_id': g, 'po_id': grn.loc[g, 'po_id'], 'customer_order_id': np.nan,
               'supplier_id': T['purchase_orders'].set_index('po_id').supplier_id[grn.loc[g, 'po_id']], 'reason': '; '.join(d.defects.dropna().unique())[:200],
               'authorized_by': QE[plant], 'status': 'closed' if closed else 'in_progress', 'tenant_id': TEN, 'plant_id': plant, 'created_at': fmt(at), 'updated_at': fmt(at)})
    for _, x in d.iterrows():
        rl.append({'return_id': rid, 'grn_line_id': x.grn_line_id, 'material_id': pol.set_index('po_line_id').material_id[x.po_line_id], 'lot_id': x.lot_id,
                   'quantity': x.qty_rejected, 'disposition': 'return_to_supplier', 'debit_note_draft_id': x.draft_id, 'tenant_id': TEN, 'plant_id': plant, 'created_at': fmt(at), 'updated_at': fmt(at)})
T['return_requests'] = pd.DataFrame(rr)
rl = pd.DataFrame(rl); rl.insert(0, 'return_line_id', [f'RTL-{k:05d}' for k in range(1, len(rl) + 1)]); T['return_lines'] = rl
log.append(f'Added return_requests ({len(rr)}) and return_lines ({len(rl)}) for supplier returns of QC-rejected quantities; no customer returns occur in the period (return_type supports both).')

# ---------------------------------------------------------------- 10. Finance requests
fc = T['finance_checks']
frq = [{'request_type': 'credit_margin_check', 'workflow_id': wf_order[r.order_id], 'order_id': r.order_id, 'requested_by': 'A-ORD', 'status': 'answered',
        'finance_response_ref': r.check_id, 'requested_at': fmt(D(r.created_at) - pd.Timedelta(minutes=1)), 'answered_at': r.created_at, 'plant_id': r.plant_id} for r in fc.itertuples()]
for r in T['proforma_invoices'].itertuples():
    frq.append({'request_type': 'proforma_invoice', 'workflow_id': wf_order[r.order_id], 'order_id': r.order_id, 'requested_by': 'A-ORD', 'status': 'answered',
                'finance_response_ref': r.pi_id, 'requested_at': fmt(D(r.issued_at) - pd.Timedelta(minutes=30)), 'answered_at': r.issued_at, 'plant_id': r.plant_id})
frq = pd.DataFrame(frq); frq.insert(0, 'finance_request_id', [f'FRQ-{k:05d}' for k in range(1, len(frq) + 1)])
frq['tenant_id'] = TEN; frq['created_at'] = frq.requested_at; frq['updated_at'] = frq.answered_at
T['finance_requests'] = frq
log.append(f'Added finance_requests ({len(frq)}): credit/margin checks and proforma requests sent to Finance, each linked to Finance\'s answer.')

# ---------------------------------------------------------------- 11. cycle counts from stock adjustments
mv = T['inventory_movements'].sort_values(['created_at', 'movement_id'])
mv['bal_after'] = mv.groupby(['material_id', 'location_id']).quantity.cumsum()
adj = mv[mv.movement_type == 'adjustment']
PLN = {'P01': 'USR-007', 'P02': 'USR-008'}
cc = pd.DataFrame({'count_id': [f'CNT-{k:05d}' for k in range(1, len(adj) + 1)], 'material_id': adj.material_id.values, 'location_id': adj.location_id.values,
    'lot_id': adj.lot_id.values, 'system_qty': (adj.bal_after - adj.quantity).round(3).values, 'counted_qty': adj.bal_after.round(3).values,
    'variance_qty': adj.quantity.values, 'adjustment_movement_id': adj.movement_id.values, 'counted_by': adj.plant_id.map(PLN).values, 'count_date': adj.created_at.values,
    'tenant_id': TEN, 'plant_id': adj.plant_id.values, 'created_at': adj.created_at.values, 'updated_at': adj.created_at.values})
T['cycle_counts'] = cc
log.append(f'Added cycle_counts ({len(cc)}): one per existing stock adjustment, with system and counted quantities reconstructed from the movement ledger.')

# ---------------------------------------------------------------- 12. shortage impacts
sa = T['shortage_alerts'].dropna(subset=['order_id'])
wo_o = wo[wo.status.isin(['planned', 'in_progress', 'completed'])].groupby('order_id')
si = []
for r in sa.itertuples():
    pwos = wo_o.get_group(r.order_id) if r.order_id in wo_o.groups else pd.DataFrame()
    for w in (pwos.itertuples() if len(pwos) else [None]):
        si.append({'alert_id': r.alert_id, 'workflow_id': wf_order[r.order_id], 'material_id': r.material_id, 'qty_short': r.qty_short, 'need_by': r.shortage_date,
                   'production_order_id': w.pwo_id if w else np.nan, 'customer_order_id': r.order_id,
                   'earliest_impact_date': min(r.shortage_date, w.start_date) if (w is not None and isinstance(w.start_date, str)) else r.shortage_date,
                   'run_id': r.run_id, 'plant_id': r.plant_id, 'created_at': r.created_at})
si = pd.DataFrame(si); si.insert(0, 'impact_id', [f'IMP-{k:05d}' for k in range(1, len(si) + 1)]); si['tenant_id'] = TEN; si['updated_at'] = si.created_at
T['shortage_impacts'] = si
log.append(f'Added shortage_impacts ({len(si)}): each order-linked shortage alert tied to the production orders it affects.')

# ---------------------------------------------------------------- 13. demand forecasts (deterministic, as of cut-off)
RUN_FC = 'RUN-FC-20261130'
iss = mv[mv.movement_type == 'issue'].copy(); iss['ts'] = D(iss.created_at)
hist = iss[iss.ts > CUTOFF - pd.Timedelta(weeks=8)].groupby(['material_id', 'plant_id']).quantity.sum().abs() / 8
open_wo = wo[wo.status.isin(['planned', 'in_progress'])].merge(bi, on='bom_id', suffixes=('', '_bom'))
open_wo['need'] = open_wo.quantity * open_wo.quantity_bom * (1 + open_wo.scrap_factor)
open_wo['week'] = ((D(open_wo.target_date) - CUTOFF.normalize()).dt.days // 7).clip(lower=0)
plan = open_wo[open_wo.week < 4].groupby(['material_id', 'plant_id', 'week']).need.sum()
mats = T['material_policies'][['material_id', 'plant_id']].drop_duplicates()
uom = dict(zip(T['materials'].material_id, T['materials'].unit_of_measure))
dfc = []
for r in mats.itertuples():
    for w in range(4):
        ws = CUTOFF.normalize() + pd.Timedelta(days=1 + 7 * w)
        pq = plan.get((r.material_id, r.plant_id, w), 0.0)
        hq = hist.get((r.material_id, r.plant_id), 0.0)
        method, q, conf = ('plan_x_bom', pq, 'high') if pq > 0 else ('moving_average_8w', hq, 'medium' if hq > 0 else 'low')
        dfc.append({'material_id': r.material_id, 'plant_id': r.plant_id, 'forecast_method': method, 'horizon_start': ws.strftime('%Y-%m-%d'),
                    'horizon_end': (ws + pd.Timedelta(days=6)).strftime('%Y-%m-%d'), 'forecast_quantity': round(q, 3), 'uom': uom[r.material_id], 'confidence': conf,
                    'generated_at': fmt(CUTOFF), 'source_snapshot_ref': 'inventory_movements<=2026-11-30; production_work_orders open', 'run_id': RUN_FC})
dfc = pd.DataFrame(dfc); dfc.insert(0, 'forecast_id', [f'DFC-{k:05d}' for k in range(1, len(dfc) + 1)]); dfc['tenant_id'] = TEN; dfc['created_at'] = fmt(CUTOFF); dfc['updated_at'] = fmt(CUTOFF)
T['demand_forecasts'] = dfc
log.append(f'Added demand_forecasts ({len(dfc)}): 4 weekly buckets per material and plant, open work orders x BOM where planned, else 8-week moving average of issues.')

# ---------------------------------------------------------------- 14. calculation runs, tenants
runs = []
agent_of = {'award_decisions': 'A-RFQ', 'debit_note_drafts': 'A-SUP', 'feasibility_plans': 'A-ORC', 'inventory_projections': 'A-INV', 'promise_checks': 'A-ORD',
            'replenishment_proposals': 'A-INV', 'shortage_alerts': 'A-INV', 'supplier_risk_assessments': 'A-SUP', 'supplier_scorecards': 'A-SUP', 'transfer_proposals': 'A-INV',
            'shortage_impacts': 'A-INV', 'demand_forecasts': 'A-INV'}
for t, ag in agent_of.items():
    d = T[t]
    if 'run_id' not in d: continue
    g = d.dropna(subset=['run_id']).groupby('run_id').agg(started_at=('created_at', 'min'), finished_at=('created_at', 'max'), rows=('created_at', 'size'))
    for rid, x in g.iterrows():
        runs.append({'run_id': rid, 'run_type': t, 'agent_id': ag, 'started_at': x.started_at, 'finished_at': x.finished_at, 'output_rows': int(x.rows), 'status': 'completed'})
runs = pd.DataFrame(runs).drop_duplicates('run_id')
runs['tenant_id'] = TEN; runs['plant_id'] = np.nan; runs['created_at'] = runs.started_at; runs['updated_at'] = runs.finished_at
T['calculation_runs'] = runs
T['tenants'] = pd.DataFrame([{'tenant_id': TEN, 'tenant_code': 'GWC-MOBILES', 'name': 'GWC Mobiles (synthetic)', 'status': 'active', 'isolation_mode': 'shared_rls',
                              'configuration_ref': 'policy_rules; sla_policies; business_calendars', 'created_at': SEED_TS, 'updated_at': SEED_TS}])
log.append(f'Added tenants (1) and calculation_runs ({len(runs)}): every run_id in the dataset now resolves to a run record.')

# ---------------------------------------------------------------- 15. column additions
pk = T['packaging_conversions'].set_index('material_id').base_qty
T['supplier_materials']['order_multiple'] = T['supplier_materials'].material_id.map(pk)
te = T['tracking_events']; carrier = dict(zip(T['carriers'].carrier_id, T['carriers'].name)); s_car = dict(zip(sh.shipment_id, sh.carrier_id))
te['source'] = np.where(te.status == 'delivered', 'pod_capture', 'carrier_api')
te['provider'] = te.shipment_id.map(s_car).map(carrier)
te['received_at'] = (D(te.event_time) + pd.Timedelta(minutes=2)).dt.strftime(FMT)
te['dedupe_key'] = [hashlib.sha1(f'{a}|{b}|{c}'.encode()).hexdigest()[:16] for a, b, c in zip(te.shipment_id, te.status, te.event_time)]
te['eta_type'] = 'predicted'
pod = T['proof_of_delivery']
pod['receiver_designation'] = pod.signed_by.str.split(',').str[0].str.strip()
pod['receiver_organisation'] = pod.signed_by.str.split(',').str[1].str.strip()
pod['discrepancy_status'] = 'none'
lc = T['llm_calls']; lc['provider'] = np.where(lc.model.str.startswith('claude'), 'anthropic', 'other')
log.append('Columns added: supplier_materials.order_multiple, tracking_events (source, provider, received_at, dedupe_key, eta_type), proof_of_delivery (receiver_designation, receiver_organisation, discrepancy_status), llm_calls.provider.')

# ---------------------------------------------------------------- write
T.update({'approval_requests': ap, 'workflow_events': ev, 'outbound_messages': om, 'order_status_history': osh, 'purchase_orders': po, 'award_decisions': aw,
          'customer_order_items': oi, 'stock_reservations': res, 'promise_checks': pc, 'shipment_packages': sp, 'tracking_events': te, 'proof_of_delivery': pod})
for name, d in T.items():
    if 'tenant_id' in d.columns:   # keep the README convention: tenant_id, plant_id, created_at, updated_at last
        tail = [c for c in ['tenant_id', 'plant_id', 'created_at', 'updated_at'] if c in d.columns]
        d = d[[c for c in d.columns if c not in tail] + tail]
    d.to_csv(f'{OUT}/{name}.csv', index=False)
open(f'{OUT}/_alignment_log.txt', 'w').write('\n'.join(log) + '\n')
print('\n'.join(log))
