"""Trusted-host pull orders and replay-safe reads. The runtime never contacts a user-selected URL."""
from copy import deepcopy
from datetime import date
import field_evidence
import field_trust
import flow
from flow import require, text, shape, ledger_hash


def validate(card, mode):
    if 'calendar' in card:
        schedule=card['calendar']
        require(isinstance(schedule,dict) and schedule,'empty calendar')
        slots={f'lag_{t}_{k}' for t,r in card['assets'].items() for k in r.get('lag_days',{})}
        require(slots,'register calendar clocks in lag_days')
        for month,delta in schedule.items():
            require(isinstance(month,str) and flow.MONTH.fullmatch(month) and date.fromisoformat(month+'-01')
                    and type(delta) is dict and delta.keys()==slots and
                    all(type(n) is int and 0<=n<=366 for n in delta.values()),
                    'calendar must bind all registered lag parameters by YYYY-MM (0..366 days)')
    if 'recheck' not in card:return
    cfg=card['recheck']
    shape(cfg,'origins','origins','recheck')
    names=cfg['origins']
    require(mode=='trace' and 'closure' in card and 'witness' in card and
            type(names) is list and 1<=len(names)<=8,'register closure, witness and at least one original holder')
    ids=[field_trust._id(s) for s in names+[card['witness']['origin']]]
    require(all(ids) and len(ids)==len(set(ids)),'duplicate, unknown or dependent original holder')
    for t,r in card['assets'].items():
        require(bool(r.get('compare')) and set(r.get('required',[])+r.get('clocks',[])) <=
                set(r['key']+r['compare']),t+': register all required fields and clocks for original comparison')


def dated(card,month):
    if 'calendar' not in card:return card
    require(month in card['calendar'],month+' 缺少已核准的业务日历，请取得该月截止日后重验')
    result=deepcopy(card)
    values=card['calendar'][month]
    for table,rule in result['assets'].items():
        for col in rule.get('lag_days',{}):
            slot=f'lag_{table}_{col}'
            result['spec']['params'][slot]=rule['lag_days'][col]=values[slot]
    return result


def orders(project, batch, month, snapshot, card):
    """This ticket carries no query text, storage address, values or expected totals."""
    return [dict(project=project,batch=batch,month=month,snapshot=snapshot,capability=card['id'],
                 binding=card['binding'],revision=card['revision'],origin=origin,
                 fields={t:r['key']+r['compare'] for t,r in card['assets'].items()})
            for origin in card.get('recheck',{}).get('origins',[])]


def inspect(folder, project, batch, month, snapshot, card, db, report, attempts):
    key=card['id']
    path=folder/'originals.json'
    replies=(flow.read(path) if path.is_file() else {}).get(key,{})
    roots=flow.read(folder/'trace.json')[key]
    approved=[roots[a['channel']] for a in attempts if a.get('verified')]
    accepted={}
    failures=[]
    def fault(code,why,origin):
        return dict(code=code,reason=why,owner=origin,next='按当期取件单向原始事件持有人重新取证，并逐键核验')
    for ticket in orders(project,batch,month,snapshot,card):
        origin=ticket['origin']
        receipt=replies.get(origin,{}) if isinstance(replies,dict) else {}
        if not isinstance(receipt,dict) or not receipt or receipt.get('status') in ('timeout','unavailable'):
            attempts.append(dict(channel='pull',origin=origin,verified=False,issues=[fault('unavailable','未取得原件',origin)]))
            continue
        issues=[]
        if (receipt.get('ticket')!=ticket or set(receipt)!={'status','ticket','ref','document','trace'}
            or receipt.get('status')!='issued' or not text(receipt.get('ref'))):
            issues=[fault('pull_scope','回执撤回、取件范围或口径不符',origin)]
        else:
            proof=receipt['document']
            rec=receipt['trace']
            issues=field_trust.verify(rec,project,batch,month,key,card['binding'],snapshot,ledger_hash(proof))
            if not issues:issues=field_trust.outside(rec,approved,origin)
            if not issues:
                issues=field_evidence.compare(db,report,proof,card['assets'],project,batch,month,key,card['revision'],calibrated=True)
            if not issues:
                approved.append(rec)
                accepted[origin]=ledger_hash(receipt)
        attempts.append(dict(channel='pull',origin=origin,verified=not issues,issues=issues))
        failures.extend(dict(i,owner=origin) for i in issues)
    if not accepted and not failures:
        failures.append(fault('pull_unavailable','独立取件未成功，不能用备用件自证','、'.join(card['recheck']['origins'])))
    return accepted,failures


def current(card, state, grant):
    """The current service must still attest every used original, including after handoff."""
    if 'recheck' not in card:return True
    entries=grant.get('confirmations')
    if not isinstance(entries,dict):return False
    live=entries.get(card['id'])
    return bool(state.get('confirmed')) and live==state['confirmed']
