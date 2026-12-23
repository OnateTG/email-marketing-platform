import { useEffect, useState } from 'react'
import { Activity, AlertTriangle, MousePointerClick, Eye, ShieldCheck } from 'lucide-react'
const API=import.meta.env.VITE_API_BASE_URL || '/api/v1'
type Report={campaign_id:string;name:string;total_recipients:number;delivery_rate:number;bounce_rate:number;complaint_rate:number;open_rate:number;click_rate:number;events:Record<string,number>}
type Reputation={account_id:string;email:string;sent:number;delivery:number;hard_bounce:number;soft_bounce:number;complaint:number;reputation_score:number;throttled:boolean;effective_daily_limit:number}
async function get<T>(path:string):Promise<T>{const r=await fetch(API+path,{credentials:'include'});if(!r.ok)throw new Error('Analytics could not be loaded');return r.json()}
export default function AnalyticsDashboard(){
 const [reports,setReports]=useState<Report[]>([]),[accounts,setAccounts]=useState<Reputation[]>([]),[error,setError]=useState('')
 useEffect(()=>{Promise.all([get<{campaigns:Report[]}>('/analytics/overview'),get<Reputation[]>('/analytics/accounts/reputation')]).then(([a,b])=>{setReports(a.campaigns);setAccounts(b)}).catch(e=>setError(e.message))},[])
 const totals=reports.reduce((a,r)=>({sent:a.sent+r.total_recipients,opens:a.opens+r.events.open,clicks:a.clicks+r.events.click,delivered:a.delivered+r.events.delivery}),{sent:0,opens:0,clicks:0,delivered:0})
 return <div className="analytics-dashboard">
  {error?<div className="panel">{error}</div>:null}
  <div className="stats">
   {[['Provider deliveries',totals.delivered,Activity],['Tracked opens',totals.opens,Eye],['Tracked clicks',totals.clicks,MousePointerClick],['Sending accounts',accounts.length,ShieldCheck]].map(([label,value,Icon]:any)=><div className="stat-card" key={label}><div className="stat-top"><span>{label}</span><Icon size={18}/></div><strong>{value}</strong><small>Across all campaigns</small></div>)}
  </div>
  <div className="panel"><div className="panel-heading"><div><h2>Campaign performance</h2><p>Rates are based on provider feedback and tracked recipient events.</p></div></div>
   {reports.length?<div className="table-wrap"><table><thead><tr><th>CAMPAIGN</th><th>DELIVERED</th><th>BOUNCE</th><th>COMPLAINT</th><th>OPEN</th><th>CLICK</th></tr></thead><tbody>{reports.map(r=><tr key={r.campaign_id}><td><strong>{r.name}</strong><small>{r.total_recipients} recipients</small></td><td>{r.delivery_rate}%</td><td>{r.bounce_rate}%</td><td>{r.complaint_rate}%</td><td>{r.open_rate}%</td><td>{r.click_rate}%</td></tr>)}</tbody></table></div>:<div className="empty"><strong>No campaign events yet</strong><span>Delivery and engagement metrics will appear when campaigns are sent and providers report events.</span></div>}
  </div>
  <div className="panel"><div className="panel-heading"><div><h2>Sending reputation</h2><p>Accounts crossing bounce or complaint thresholds are automatically throttled.</p></div></div>
   {accounts.length?<div className="table-wrap"><table><thead><tr><th>ACCOUNT</th><th>SCORE</th><th>SENT</th><th>HARD BOUNCE</th><th>COMPLAINTS</th><th>PROTECTION</th></tr></thead><tbody>{accounts.map(a=><tr key={a.account_id}><td><strong>{a.email}</strong></td><td>{a.reputation_score}/100</td><td>{a.sent}</td><td>{a.hard_bounce}</td><td>{a.complaint}</td><td>{a.throttled?<span className="status error"><AlertTriangle size={13}/> Throttled · {a.effective_daily_limit}/day</span>:<span className="status connected">Normal</span>}</td></tr>)}</tbody></table></div>:<div className="empty"><strong>No sending accounts</strong></div>}
  </div>
 </div>
}
