import { useEffect, useState, type FormEvent } from 'react'
import AudienceManager from './AudienceManager'
import CampaignManager from './CampaignManager'
import AnalyticsDashboard from './AnalyticsDashboard'
import AutomationManager from './AutomationManager'
import DeliverabilityIntelligence from './DeliverabilityIntelligence'
import PerformanceReports from './PerformanceReports'
import TemplatesManager from './TemplatesManager'
import { LayoutDashboard, Send, Users, Mail, Layers, Settings, BarChart3, Plug, ShieldCheck, Plus, Bell, ChevronDown, ArrowUpRight, CircleCheck, FileText, Workflow, X, Trash2, Power, Server, RefreshCw, Activity } from 'lucide-react'

const API = import.meta.env.VITE_API_BASE_URL || '/api/v1'
const nav = [
  {label:'Overview',icon:LayoutDashboard},{label:'Campaigns',icon:Send},{label:'Audiences',icon:Users},
  {label:'Automations',icon:Workflow},{label:'Templates',icon:FileText},{label:'Sending accounts',icon:Plug},
  {label:'Sending pools',icon:Layers},{label:'Analytics',icon:BarChart3},{label:'Reports',icon:BarChart3},{label:'Deliverability',icon:ShieldCheck}
]
type Account = {id:string;type:'gmail'|'smtp';email:string;display_name:string;status:string;config:Record<string,any>;daily_limit:number|null;hourly_limit:number|null}
type Pool = {id:string;name:string;description:string;active:boolean;members:{account_id:string;email:string;type:string;status:string;weight:number;enabled:boolean}[]}
const stats = [
  {label:'Total subscribers',note:'Connect an audience to begin',icon:Users},
  {label:'Campaigns sent',note:'Your campaign activity',icon:Send},
  {label:'Average click rate',note:'Calculated from tracked clicks',icon:ArrowUpRight},
  {label:'Active automations',note:'Your automated journeys',icon:Workflow}
]
async function api(path:string, options:RequestInit={}) {
  const csrf=document.cookie.split('; ').find(x=>x.startsWith('doven_csrf='))?.split('=').slice(1).join('=')||''
  const response = await fetch(API+path,{credentials:'include',...options,headers:{'Content-Type':'application/json','X-CSRF-Token':decodeURIComponent(csrf),...(options.headers||{})}})
  if(!response.ok){const body=await response.json().catch(()=>({}));throw new Error(body.detail||`Request failed (${response.status})`)}
  if(response.status===204)return null
  return response.json()
}
export default function App() {
  const [active,setActive] = useState('Overview')
  const [authenticated,setAuthenticated] = useState(false)
  const [authChecking,setAuthChecking] = useState(true)
  const [loginPassword,setLoginPassword] = useState('')
  const [loginError,setLoginError] = useState('')
  const [dashboard,setDashboard] = useState<any>(null)
  const [workerHealth,setWorkerHealth] = useState<'healthy'|'unavailable'|'checking'>('checking')
  const [settingsData,setSettingsData] = useState<any>(null)
  const [accounts,setAccounts] = useState<Account[]>([])
  const [pools,setPools] = useState<Pool[]>([])
  const [modal,setModal] = useState<'smtp'|'pool'|null>(null)
  const [busy,setBusy] = useState(false)
  const [notice,setNotice] = useState('')
  const [error,setError] = useState('')
  const [systemHealth,setSystemHealth] = useState<'checking'|'ready'|'degraded'>('checking')
  const [smtp,setSmtp] = useState({email:'',display_name:'',host:'',port:'587',security:'starttls',username:'',password:'',daily_limit:'',hourly_limit:''})
  const [poolName,setPoolName] = useState('')
  const [poolDescription,setPoolDescription] = useState('')
  const [poolAccount,setPoolAccount] = useState<Record<string,string>>({})

  async function refresh(){
    try { const [a,p]=await Promise.all([api('/accounts'),api('/pools')]);setAccounts(a);setPools(p);setError('') }
    catch(e){setError(e instanceof Error?e.message:'Could not load data')}
  }
  async function checkHealth(){
    try{const response=await fetch(API+'/health/ready');setSystemHealth(response.ok?'ready':'degraded')}
    catch{setSystemHealth('degraded')}
  }
  async function loadDashboard(){try{setDashboard(await api('/dashboard/summary'))}catch{}}
  async function checkWorkers(){try{const r=await fetch(API+'/health/workers',{credentials:'include'});const d=await r.json();setWorkerHealth(r.ok&&d.status==='healthy'?'healthy':'unavailable')}catch{setWorkerHealth('unavailable')}}
  async function login(e:FormEvent){e.preventDefault();setLoginError('');try{const r=await fetch(API+'/auth/login',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:loginPassword})});if(!r.ok)throw new Error('Incorrect password');setAuthenticated(true);setLoginPassword('');await refresh();await loadDashboard();await checkHealth();await checkWorkers()}catch(e){setLoginError(e instanceof Error?e.message:'Login failed')}}
  async function logout(){await api('/auth/logout',{method:'POST'}).catch(()=>{});setAuthenticated(false);setAccounts([]);setPools([])}
  useEffect(()=>{fetch(API+'/auth/me',{credentials:'include'}).then(r=>{if(r.ok){setAuthenticated(true);refresh();loadDashboard();checkHealth();checkWorkers()}}).finally(()=>setAuthChecking(false));const timer=window.setInterval(()=>{if(authenticated){checkHealth();checkWorkers();loadDashboard()}},30000);const params=new URLSearchParams(location.search);if(params.get('connected')==='gmail'){setNotice('Gmail account connected successfully');history.replaceState({},'',location.pathname)}return()=>window.clearInterval(timer)},[authenticated])
  async function connectGmail(){
    // Google sign-in opens in a small popup so the dashboard keeps its place; falls back to a full-page redirect if popups are blocked.
    const w=Math.min(520,window.screen.width-40),h=Math.min(700,window.screen.height-80)
    const popup=window.open(API+'/accounts/gmail/connect','doven-gmail',`width=${w},height=${h},left=${Math.round((window.screen.width-w)/2)},top=${Math.round((window.screen.height-h)/2)},popup=yes`)
    if(!popup){window.location.href=API+'/accounts/gmail/connect'}
  }
  useEffect(()=>{
    let channel:BroadcastChannel|null=null
    try{channel=new BroadcastChannel('doven-gmail');channel.onmessage=()=>{setNotice('Gmail account connected successfully');refresh()}}catch{}
    return()=>{channel?.close()}
  },[])
  async function saveSmtp(){
    setBusy(true);setError('');setNotice('')
    try{
      await api('/accounts/smtp',{method:'POST',body:JSON.stringify({...smtp,port:Number(smtp.port),daily_limit:smtp.daily_limit?Number(smtp.daily_limit):null,hourly_limit:smtp.hourly_limit?Number(smtp.hourly_limit):null})})
      setModal(null);setSmtp({email:'',display_name:'',host:'',port:'587',security:'starttls',username:'',password:'',daily_limit:'',hourly_limit:''});setNotice('SMTP account verified and saved');await refresh()
    }catch(e){setError(e instanceof Error?e.message:'Could not save SMTP account')}finally{setBusy(false)}
  }
  async function disableAccount(a:Account){
    try{await api(`/accounts/${a.id}/${a.status==='disabled'?'enable':'disable'}`,{method:'POST'});await refresh()}
    catch(e){setError(e instanceof Error?e.message:'Account update failed')}
  }
  async function removeAccount(a:Account){
    if(!confirm(`Remove ${a.email}?`))return
    try{await api(`/accounts/${a.id}`,{method:'DELETE'});await refresh();setNotice('Account removed')}
    catch(e){setError(e instanceof Error?e.message:'Could not remove account')}
  }
  async function createPool(){
    setBusy(true)
    try{await api('/pools',{method:'POST',body:JSON.stringify({name:poolName,description:poolDescription})});setPoolName('');setPoolDescription('');setModal(null);await refresh();setNotice('Sending pool created')}
    catch(e){setError(e instanceof Error?e.message:'Could not create pool')}finally{setBusy(false)}
  }
  async function addMember(pool:Pool){
    const id=poolAccount[pool.id];if(!id)return
    try{await api(`/pools/${pool.id}/members`,{method:'POST',body:JSON.stringify({account_id:id,weight:1})});setPoolAccount({...poolAccount,[pool.id]:''});await refresh()}
    catch(e){setError(e instanceof Error?e.message:'Could not add account to pool')}
  }
  async function removeMember(pool:Pool,accountId:string){
    try{await api(`/pools/${pool.id}/members/${accountId}`,{method:'DELETE'});await refresh()}
    catch(e){setError(e instanceof Error?e.message:'Could not remove pool member')}
  }
  async function removePool(pool:Pool){
    if(!confirm(`Delete sending pool "${pool.name}"?`))return
    try{await api(`/pools/${pool.id}`,{method:'DELETE'});await refresh()}
    catch(e){setError(e instanceof Error?e.message:'Could not delete pool')}
  }

  if(authChecking)return <div className="login-screen"><div className="panel">Checking secure session…</div></div>
  if(!authenticated)return <div className="login-screen"><form className="login-card" onSubmit={login}><div className="brand"><div className="brand-mark">d</div><span>Doven<span className="brand-light"> marketing</span></span></div><h1>Welcome back</h1><p>Sign in to your private marketing workspace.</p>{loginError&&<div className="error">{loginError}</div>}<label>Owner password<input type="password" autoFocus autoComplete="current-password" value={loginPassword} onChange={e=>setLoginPassword(e.target.value)}/></label><button className="primary" type="submit">Sign in</button></form></div>
  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">d</div><span>Doven<span className="brand-light"> marketing</span></span></div>
      <div className="workspace-label">WORKSPACE</div>
      <nav>{nav.map(item=><button key={item.label} className={active===item.label?'nav-item active':'nav-item'} onClick={()=>setActive(item.label)}><item.icon size={18}/><span>{item.label}</span></button>)}</nav>
      <div className="sidebar-bottom"><button className={active==='Settings'?'nav-item active':'nav-item'} onClick={()=>{setActive('Settings');api('/settings').then(setSettingsData).catch(e=>setError(e.message))}}><Settings size={18}/>Settings</button><button className="nav-item" onClick={logout}>Sign out</button><div className="profile"><div className="avatar">O</div><div><strong>Personal workspace</strong><small>Single-user account</small></div><ChevronDown size={16}/></div></div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="crumb">Workspace <span>/</span> {active}</div><div className="top-actions"><span className={`system-health ${systemHealth}`} title="Database and Redis readiness"><Activity size={15}/>{systemHealth==='ready'?'System healthy':systemHealth==='degraded'?'System degraded':'Checking system'}</span><span className={`system-health ${workerHealth==='healthy'?'ready':'degraded'}`} title="RQ worker heartbeat">Worker {workerHealth}</span><button className="icon-btn" onClick={()=>{refresh();checkHealth()}}><RefreshCw size={17}/></button><div className="avatar small">O</div></div></header>
      <section className="content">
        {notice&&<div className="notice"><CircleCheck size={16}/>{notice}<button onClick={()=>setNotice('')}><X size={14}/></button></div>}
        {error&&<div className="error">{error}<button onClick={()=>setError('')}><X size={14}/></button></div>}
        <div className="welcome-row"><div><div className="eyebrow">YOUR MARKETING WORKSPACE</div><h1>{active==='Overview'?'Good to see you.':active}</h1><p>Plan, send and understand your email marketing.</p></div>{active==='Sending accounts'?<button className="primary" onClick={()=>setModal('smtp')}><Plus size={17}/> Add sending account</button>:active==='Sending pools'?<button className="primary" onClick={()=>setModal('pool')}><Plus size={17}/> Create sending pool</button>:<button className="primary" onClick={()=>setActive('Campaigns')}><Plus size={17}/> Create campaign</button>}</div>
        {active==='Audiences'?<AudienceManager notify={setNotice}/>:null}
        {active==='Campaigns'?<CampaignManager notify={setNotice}/>:null}
        {active==='Analytics'?<AnalyticsDashboard/>:null}
        {active==='Reports'?<PerformanceReports/>:null}
        {active==='Deliverability'?<DeliverabilityIntelligence/>:null}
        {active==='Automations'?<AutomationManager notify={setNotice}/>:null}
        {active==='Templates'?<TemplatesManager/>:null}
        {active==='Settings'?<div className="panel"><div className="panel-heading"><div><h2>Application settings</h2><p>Operational configuration. Secrets are never returned to the browser.</p></div></div>{settingsData?<div className="settings-grid">{Object.entries(settingsData).map(([k,v])=><div key={k}><small>{k.replace(/_/g,' ')}</small><strong>{String(v)}</strong></div>)}</div>:<p className="muted">Loading configuration…</p>}<div className="settings-actions"><p>Secrets, provider credentials and database URLs must be changed in your server-side environment file or secrets manager, never in this browser.</p><button className="outline" onClick={()=>api('/settings').then(setSettingsData)}>Refresh settings</button></div></div>:null}
        {active==='Overview'?<><div className="stats">{stats.map((s,i)=><div className="stat-card" key={s.label}><div className="stat-top"><span>{s.label}</span><s.icon size={18}/></div><strong>{dashboard?[dashboard.subscribers,dashboard.campaigns_sent,`${dashboard.click_rate}%`,dashboard.active_automations][i]:'—'}</strong><small>{s.note}</small></div>)}</div><div className="grid"><div className="panel"><div className="panel-heading"><div><h2>Recent campaigns</h2><p>Latest campaign activity in your workspace.</p></div><button className="subtle" onClick={()=>setActive('Campaigns')}>View campaigns <ArrowUpRight size={15}/></button></div>{dashboard?.recent_campaigns?.length?<div className="table-wrap"><table><thead><tr><th>CAMPAIGN</th><th>STATUS</th></tr></thead><tbody>{dashboard.recent_campaigns.map((c:any)=><tr key={c.id}><td>{c.name}</td><td>{c.status}</td></tr>)}</tbody></table></div>:<div className="empty"><div className="empty-icon"><Send size={22}/></div><strong>No campaigns yet</strong><span>Connect a sending account and import an opted-in audience to begin.</span><button className="outline" onClick={()=>setActive('Sending accounts')}><Plus size={16}/> Connect sending account</button></div>}</div><div className="panel side-panel"><div className="panel-heading"><div><h2>Getting started</h2><p>Set up the essentials first.</p></div></div>{[{icon:Plug,title:'Connect a sending account',sub:'Gmail or custom SMTP'},{icon:Users,title:'Import your audience',sub:'Add opted-in subscribers'},{icon:Mail,title:'Create an email template',sub:'Save a reusable design'},{icon:CircleCheck,title:'Send a test email',sub:'Check desktop and mobile layouts'}].map(x=><div className="check-row" key={x.title}><div className="check-icon"><x.icon size={17}/></div><div><strong>{x.title}</strong><small>{x.sub}</small></div><span className="pending">Next</span></div>)}</div></div></>:null}
        {active==='Sending accounts'?<div className="panel"><div className="panel-heading"><div><h2>Connected sending accounts</h2><p>Connect Gmail accounts or custom SMTP mailboxes. Credentials are never displayed after saving.</p></div><button className="outline" onClick={connectGmail}><Plus size={15}/> Connect Gmail</button></div>{accounts.length===0?<div className="empty"><div className="empty-icon"><Plug size={22}/></div><strong>No sending accounts connected</strong><span>Connect one or more Gmail accounts, or add a mailbox using your SMTP server details.</span><div className="action-row"><button className="outline" onClick={connectGmail}>Connect Gmail</button><button className="primary" onClick={()=>setModal('smtp')}><Plus size={15}/> Add custom SMTP</button></div></div>:<div className="table-wrap"><table><thead><tr><th>ACCOUNT</th><th>TYPE</th><th>STATUS</th><th>DAILY CAP</th><th>ACTIONS</th></tr></thead><tbody>{accounts.map(a=><tr key={a.id}><td><strong>{a.display_name||a.email}</strong><small>{a.email}</small></td><td><span className="type-pill">{a.type==='gmail'?'Gmail API':'Custom SMTP'}</span></td><td><span className={`status ${a.status}`}>{a.status.replace('_',' ')}</span></td><td>{a.daily_limit??'100 (app default)'}</td><td><div className="row-actions"><button title={a.status==='disabled'?'Enable':'Disable'} onClick={()=>disableAccount(a)}><Power size={15}/></button><button title="Remove" onClick={()=>removeAccount(a)}><Trash2 size={15}/></button></div></td></tr>)}</tbody></table></div>}</div>:null}
        {active==='Sending pools'?<div className="pool-list">{pools.length===0?<div className="panel empty"><div className="empty-icon"><Layers size={22}/></div><strong>No sending pools yet</strong><span>Create a pool to group accounts that should share campaign delivery.</span><button className="primary" onClick={()=>setModal('pool')}><Plus size={15}/> Create sending pool</button></div>:pools.map(pool=><div className="panel pool-card" key={pool.id}><div className="panel-heading"><div><h2>{pool.name}</h2><p>{pool.description||'No description'} · {pool.members.length} account(s)</p></div><button className="danger-ghost" onClick={()=>removePool(pool)}><Trash2 size={15}/> Delete pool</button></div>{pool.members.map(m=><div className="member-row" key={m.account_id}><div className="check-icon"><Server size={16}/></div><div><strong>{m.email}</strong><small>{m.type==='gmail'?'Gmail API':'Custom SMTP'} · {m.status}</small></div><button className="danger-ghost" onClick={()=>removeMember(pool,m.account_id)}><X size={15}/> Remove</button></div>)}<div className="add-member"><select value={poolAccount[pool.id]||''} onChange={e=>setPoolAccount({...poolAccount,[pool.id]:e.target.value})}><option value="">Choose a connected account...</option>{accounts.filter(a=>a.status==='connected'&&!pool.members.some(m=>m.account_id===a.id)).map(a=><option value={a.id} key={a.id}>{a.email}</option>)}</select><button className="outline" onClick={()=>addMember(pool)} disabled={!poolAccount[pool.id]}><Plus size={14}/> Add account</button></div></div>)}</div>:null}
        {active!=='Overview'&&active!=='Sending accounts'&&active!=='Sending pools'&&active!=='Audiences'&&active!=='Campaigns'&&active!=='Automations'&&active!=='Analytics'&&active!=='Reports'&&active!=='Deliverability'&&active!=='Templates'&&active!=='Settings'?<div className="panel placeholder"><div className="empty-icon"><Layers size={22}/></div><h2>{active} workspace</h2><p>This section will be implemented in the next milestones.</p></div>:null}
      </section>
    </main>
    {modal&&<div className="modal-backdrop" onClick={()=>setModal(null)}><div className="modal" onClick={e=>e.stopPropagation()}><div className="modal-head"><div><h2>{modal==='smtp'?'Add custom SMTP account':'Create sending pool'}</h2><p>{modal==='smtp'?'Verify your SMTP settings before saving credentials.':'Group sending accounts for use in campaigns.'}</p></div><button className="icon-btn" onClick={()=>setModal(null)}><X size={18}/></button></div>
      {modal==='smtp'?<div className="form-grid"><label>Email address<input value={smtp.email} onChange={e=>setSmtp({...smtp,email:e.target.value})} placeholder="newsletter@example.com"/></label><label>Display name<input value={smtp.display_name} onChange={e=>setSmtp({...smtp,display_name:e.target.value})} placeholder="Example Newsletter"/></label><label>SMTP host<input value={smtp.host} onChange={e=>setSmtp({...smtp,host:e.target.value})} placeholder="smtp.example.com"/></label><label>Port<input type="number" value={smtp.port} onChange={e=>setSmtp({...smtp,port:e.target.value})}/></label><label>Connection security<select value={smtp.security} onChange={e=>setSmtp({...smtp,security:e.target.value})}><option value="starttls">STARTTLS</option><option value="ssl">SSL/TLS</option><option value="none">None (not recommended)</option></select></label><label>SMTP username<input value={smtp.username} onChange={e=>setSmtp({...smtp,username:e.target.value})} placeholder="Usually your email address"/></label><label className="full">SMTP password<input type="password" value={smtp.password} onChange={e=>setSmtp({...smtp,password:e.target.value})}/></label><label>Daily limit (optional)<input type="number" value={smtp.daily_limit} onChange={e=>setSmtp({...smtp,daily_limit:e.target.value})} placeholder="Leave blank to configure later"/></label><label>Hourly limit (optional)<input type="number" value={smtp.hourly_limit} onChange={e=>setSmtp({...smtp,hourly_limit:e.target.value})}/></label><div className="form-foot"><span>Credentials are encrypted at rest.</span><button className="primary" disabled={busy||!smtp.email||!smtp.host||!smtp.password} onClick={saveSmtp}>{busy?'Verifying...':'Verify & save account'}</button></div></div>:<div className="form-grid"><label className="full">Pool name<input value={poolName} onChange={e=>setPoolName(e.target.value)} placeholder="Main newsletter pool"/></label><label className="full">Description<textarea value={poolDescription} onChange={e=>setPoolDescription(e.target.value)} placeholder="What campaigns will use this pool?"/></label><div className="form-foot"><span>You can add connected accounts after creating it.</span><button className="primary" disabled={busy||!poolName.trim()} onClick={createPool}>{busy?'Creating...':'Create pool'}</button></div></div>}
    </div></div>}
  </div>
}
