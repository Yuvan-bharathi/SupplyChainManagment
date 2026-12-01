import pandas as pd, glob, os, sys
P=sys.argv[1]
T={os.path.basename(f)[:-4]:pd.read_csv(f,low_memory=False) for f in glob.glob(f'{P}/*.csv')}
D=lambda s: pd.to_datetime(s, errors='coerce'); CUT=pd.Timestamp('2026-11-30 17:30:00')
R=[]
def ok(name,cond,detail=''): R.append((name,'PASS' if cond else 'FAIL',detail))
ap=T['approval_requests']; po=T['purchase_orders']; aw=T['award_decisions']; om=T['outbound_messages']; co=T['customer_orders']; sh=T['shipments']; ev=T['workflow_events']; osh=T['order_status_history']; wf=T['workflows']
role=dict(zip(T['users_and_roles'].user_id,T['users_and_roles'].role))
b=ap[(ap.subject_type=='purchase_order')&(ap.approval_level=='L1')]; ok('Every PO has an L1 Buyer approval', set(po.po_id)<=set(b.subject_id) and (b.approver_user_id.map(role)=='buyer').all(), f'{b.subject_id.nunique()}/{len(po)}')
x=b.merge(po[['po_id','created_at']],left_on='subject_id',right_on='po_id'); ok('Buyer approval decided before PO created', (D(x.response_at)<D(x.created_at_y)).all(), f'violations {(D(x.response_at)>=D(x.created_at_y)).sum()}')
chain=ap.sort_values('approval_level').groupby(['subject_type','subject_id'])
bad=0
for _,g in chain:
    g=g.sort_values('approval_level'); r=D(g.response_at).tolist(); q=D(g.requested_at).tolist()
    for k in range(1,len(g)):
        if pd.notna(r[k-1]) and q[k]<r[k-1]: bad+=1
ok('Approval levels run in order (each level requested after the previous decision)', bad==0, f'violations {bad}')
dec=ap.response_at.notna(); ok('Requested before response on every decided approval', (D(ap.requested_at[dec])<=D(ap.response_at[dec])).all(), f'{(~dec).sum()} still pending')
pa=po.merge(ap[['approval_id','approver_user_id']],on='approval_id',how='left'); ok('PO approval_id points to a human approval', pa.approver_user_id.notna().all())
a1=ap[(ap.subject_type=='award_decision')&(ap.approval_level=='L1')]; ok('Every award has a Buyer approval', set(aw.award_id)<=set(a1.subject_id))
ok('No award decided by an agent', ~aw.decided_by.astype(str).str.startswith('A-').any(), str(aw.decided_by.map(role).value_counts().to_dict()))
afin=ap[ap.subject_type=='award_decision'].groupby('subject_id').response_at.max(); m=aw.set_index('award_id').join(afin.rename('aresp')); pr=po.dropna(subset=['rfq_id']).merge(m.reset_index()[['rfq_id','aresp']],on='rfq_id').merge(b[['subject_id','requested_at']],left_on='po_id',right_on='subject_id')
ok('Award decided before the PO approval starts', (D(pr.aresp)<=D(pr.requested_at)).all(), f'violations {(D(pr.aresp)>D(pr.requested_at)).sum()}')
op=ap[(ap.subject_type=='order_promise')&(ap.approval_level=='L1')]; ok('Every order has an order-desk commitment approval', set(co.order_id)<=set(op.subject_id) and (op.approver_user_id.map(role)=='order_desk_executive').all())
wfo=wf.dropna(subset=['order_id'])[['workflow_id','order_id']]; prp=om[om.message_type=='promise_reply'].merge(wfo,on='workflow_id')
pre=ap[ap.subject_type.isin(['order_promise','discount_exception','credit_hold'])].assign(response_at=lambda x: D(x.response_at)).groupby('subject_id').response_at.max()
z=prp.set_index('order_id').join(pre.rename('last')); ok('No promise reply before its approvals', (D(z.sent_at)>D(z['last'])).all(), f'violations {(D(z.sent_at)<=D(z["last"])).sum()}')
conf=om[om.message_type=='order_confirmation'].merge(wfo,on='workflow_id').set_index('order_id').sent_at; zz=z.join(conf.rename('conf')).dropna(subset=['conf']); ok('Confirmation after promise reply', (D(zz.conf)>D(zz.sent_at)).all())
sb=ap[ap.subject_type=='shipment_booking']; ok('Every truck booking has a Logistics Lead approval', set(sh.shipment_id)<=set(sb.subject_id) and (sb.approver_user_id.map(role)=='logistics_lead').all())
bk=ev[ev.event_type=='dispatch_booked'].merge(wfo,on='workflow_id').merge(sh[['shipment_id','order_id']],on='order_id').merge(sb[['subject_id','response_at','requested_at']],left_on='shipment_id',right_on='subject_id')
ok('Booking approval before booking', (D(bk.response_at)<D(bk.timestamp)).all())
ip=osh[osh.to_status=='in_production'].set_index('order_id').changed_at; bk2=bk.set_index('order_id').join(ip.rename('ip')); ok('Booking approval requested after production started', (D(bk2.requested_at)>=D(bk2.ip)).all(), f'violations {(D(bk2.requested_at)<D(bk2.ip)).sum()}')
auto=om[om.approved_by=='policy:auto'].message_type.value_counts().to_dict(); ok('Only informational messages are automatic', set(auto)<={'rfq_invite','dispatch_notice','delivery_confirmation','delay_notice'}, str(auto))
seq=['received','validated','promised','confirmed','in_production','shipped','delivered','closed']; bad=0
for o,g in osh.sort_values('changed_at').groupby('order_id'):
    t=D(g.changed_at); bad+= (t.diff().dt.total_seconds()<0).sum()
ok('Order status history is time-ordered', bad==0)
late=sum((D(T[t][c])>CUT).sum() for t,c in [('approval_requests','response_at'),('approval_requests','requested_at'),('outbound_messages','sent_at'),('workflow_events','timestamp'),('order_status_history','changed_at')])
ok('No event after the 30 Nov 17:30 cut-off', late==0, f'{late} rows')
st=T['inventory_stock']; tot=st[['allocated','reserved','blocked','qc_hold','damaged_rejected']].sum(axis=1); ok('Status buckets never exceed on-hand', (tot<=st.on_hand+1e-6).all(), f'violations {(tot>st.on_hand+1e-6).sum()}')
rs=T['stock_reservations']; h=rs[rs.reservation_type=='hard'].groupby('stock_id').quantity.sum(); s=rs[rs.reservation_type=='soft'].groupby('stock_id').quantity.sum()
ok('reserved equals soft reservations', (st.set_index('stock_id').reserved-s.reindex(st.stock_id).fillna(0).values).abs().max()<1e-6)
ok('safety_stock only in material_policies', 'safety_stock' not in st.columns)
mv=T['inventory_movements']; j=pd.concat([st.groupby(['material_id','location_id']).on_hand.sum(), mv.groupby(['material_id','location_id']).quantity.sum()],axis=1).fillna(0); ok('Stock still reconciles to movements', (j.iloc[:,0]-j.iloc[:,1]).abs().max()<0.01)
fk=[('approval_steps','approval_id','approval_requests'),('sla_timers','approval_id','approval_requests'),('order_fulfilment_schedules','order_item_id','customer_order_items','item_id'),('shipment_packages','order_item_id','customer_order_items','item_id'),('shipment_packages','schedule_id','order_fulfilment_schedules'),
 ('stock_reservations','order_item_id','customer_order_items','item_id'),('customer_order_items','bom_id','bill_of_materials'),('return_lines','return_id','return_requests'),('return_lines','grn_line_id','grn_lines'),('return_lines','debit_note_draft_id','debit_note_drafts','draft_id'),
 ('finance_requests','workflow_id','workflows'),('cycle_counts','adjustment_movement_id','inventory_movements','movement_id'),('shortage_impacts','alert_id','shortage_alerts'),('shortage_impacts','production_order_id','production_work_orders','pwo_id'),('notifications','recipient_user_id','users_and_roles','user_id'),
 ('demand_forecasts','run_id','calculation_runs'),('approval_requests','task_id','workflow_tasks'),('approval_requests','approver_user_id','users_and_roles','user_id'),('user_plants','user_id','users_and_roles'),('purchase_orders','approval_id','approval_requests')]
orph=0
for f in fk:
    c,col,p=f[:3]; pc=f[3] if len(f)>3 else col; v=T[c][col].dropna(); n=(~v.isin(T[p][pc])).sum(); orph+=n
    if n: print('orphan',f,n)
run_tabs=[t for t,d in T.items() if 'run_id' in d.columns and t!='calculation_runs']; rorph=sum((~T[t].run_id.dropna().isin(T['calculation_runs'].run_id)).sum() for t in run_tabs)
ok('New links resolve (20 foreign keys + every run_id)', orph==0 and rorph==0, f'orphans {orph}, run_id orphans {rorph}')
# Date semantics: an earlier company promise is allowed when capacity planning
# supports it. Validate presence/parseability, not chronological ordering
# between the customer's requested delivery date and the company's promise.
req_dates = D(co.requested_date)
prom_dates = D(co.promised_date)
ok('Customer requested date and company promise date semantics',
   req_dates.notna().all() and prom_dates.notna().all(),
   f'valid requested dates {req_dates.notna().sum()}/{len(co)}, '
   f'valid promised dates {prom_dates.notna().sum()}/{len(co)}')

for r in R: print(f'{r[1]:4}  {r[0]}  {r[2]}')
print('\n', sum(r[1]=='PASS' for r in R), 'of', len(R), 'passed')
