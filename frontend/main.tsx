import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import './style.css'

// The Google sign-in popup lands on /app?connected=gmail: tell the dashboard window, then close this popup.
const isGmailPopupDone=new URLSearchParams(window.location.search).get('connected')==='gmail'&&window.name==='doven-gmail'
function GmailPopupDone(){
  React.useEffect(()=>{
    try{const c=new BroadcastChannel('doven-gmail');c.postMessage('connected');c.close()}catch{}
    const t=window.setTimeout(()=>window.close(),400);return()=>window.clearTimeout(t)
  },[])
  return <div style={{display:'grid',placeItems:'center',minHeight:'100vh',fontFamily:'system-ui,sans-serif',textAlign:'center',padding:24}}><div><h2 style={{margin:'0 0 8px'}}>Gmail account connected</h2><p style={{color:'#5d6560',margin:0}}>You can close this window and return to the dashboard.</p></div></div>
}
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode>{isGmailPopupDone?<GmailPopupDone />:<App />}</React.StrictMode>)
