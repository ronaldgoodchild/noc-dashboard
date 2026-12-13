function initTheme(){ if(localStorage.getItem('noc_theme')==='light'){document.body.classList.add('light');document.getElementById('themeToggle').textContent='☀️';} }
function toggleTheme(){ const l=document.body.classList.toggle('light'); localStorage.setItem('noc_theme',l?'light':'dark'); document.getElementById('themeToggle').textContent=l?'☀️':'🌙'; refreshChartTheme(); }

let countdown=SCAN_INTERVAL, cdTimer=null, scanInterval=SCAN_INTERVAL;
function startCountdown(){ if(cdTimer)clearInterval(cdTimer); cdTimer=setInterval(()=>{ countdown--; const e=document.getElementById('countdown'); if(e)e.textContent=countdown+'s'; if(countdown<=0){countdown=scanInterval; loadOverview();} },1000); }

function cssVar(n){ return getComputedStyle(document.body).getPropertyValue(n).trim(); }
function gridColor(){ return document.body.classList.contains('light')?'rgba(0,0,0,0.08)':'rgba(255,255,255,0.07)'; }
function tickColor(){ return cssVar('--text-dim'); }

const charts={};
function pctColor(p){ return p<60?cssVar('--green'):(p<80?cssVar('--yellow'):cssVar('--red')); }

function renderKpis(s,nodes){
    if(s.avg_ms!=null) document.getElementById('kpi-ms').innerHTML=s.avg_ms+'<span class="unit"> ms</span>';
    const m=s.metrics||{}, active=(s.total||0)-(s.maintenance||0);
    const set=(id,html,col)=>{const e=document.getElementById(id); if(e){e.innerHTML=html; if(col)e.style.color=col;}};
    set('kpi-online', (s.online||0)+'<span class="unit">/'+active+'</span>', s.online===active?cssVar('--green'):(s.online>0?cssVar('--yellow'):cssVar('--red')));
    set('kpi-offline', (s.offline||0), (s.offline||0)===0?cssVar('--green'):cssVar('--red'));
    set('kpi-maint', (s.maintenance||0));
    const net=s.internet;
    if(net){ set('kpi-internet', net.down+'<span class="unit"> ↓</span>'); document.getElementById('kpi-internet-foot').textContent=net.up+' ↑ · '+net.ping+' ms'; }
    else { set('kpi-internet','—'); document.getElementById('kpi-internet-foot').textContent='no test yet'; }
    const gauge=(vid,bid,v)=>{ const ve=document.getElementById(vid),be=document.getElementById(bid); if(v==null){ve.textContent='—';be.style.width='0';return;} ve.innerHTML=v+'<span class="unit">%</span>'; ve.style.color=pctColor(v); be.style.width=v+'%'; be.style.background=pctColor(v); };
    gauge('kpi-cpu','kpi-cpu-bar',m.cpu_avg); gauge('kpi-ram','kpi-ram-bar',m.ram_avg);
    set('kpi-plex', m.plex_streams!=null?m.plex_streams:'—');
    set('kpi-dl', m.dl_count!=null?m.dl_count:'—');
    document.getElementById('kpi-dl-foot').textContent=(m.dl_mb>0)?m.dl_mb+' MB left':'idle';
    const pill=document.getElementById('healthPill'), pt=document.getElementById('healthPillText');
    pill.classList.remove('good','warn','bad'); pill.classList.add(s.health||'good');
    const dn=(nodes||[]).filter(n=>n.online===false&&!n.in_maintenance).map(n=>n.name); const dnShown=dn.slice(0,3).join(', ')+(dn.length>3?' +'+(dn.length-3)+' more':'');
    pt.textContent=(s.health==='good')?'All systems operational':(s.health==='warn'?((s.offline||0)+' server'+((s.offline===1)?'':'s')+' down'+(dnShown?': '+dnShown:'')):'All servers down');
    pill.title=dn.length?'Down: '+dn.join(', '):'';
}

function renderSpeedTest(net){
    const set=(id,v)=>{const e=document.getElementById(id); if(e)e.textContent=v;};
    if(net){
        set('st-down', net.down); set('st-up', net.up); set('st-ping', net.ping);
        set('st-server', net.server||'—'); set('st-ts', net.ts||'—');
    } else {
        set('st-down','—'); set('st-up','—'); set('st-ping','—');
        set('st-server','—'); set('st-ts','never');
    }
}

async function runOverviewSpeedTest(btn){
    const orig=btn.textContent; btn.disabled=true; btn.textContent='⏳ Testing… (~25s)';
    const st=document.getElementById('st-status'); if(st){ st.textContent='Running…'; st.style.color=cssVar('--text-dim'); }
    try{
        const r=await fetch('/api/speedtest',{method:'POST'}); const res=await r.json();
        if(res.error){ if(st){ st.textContent='❌ '+res.error; st.style.color=cssVar('--red'); } }
        else {
            renderSpeedTest({down:res.download_mbps,up:res.upload_mbps,ping:res.ping_ms,server:res.server,ts:new Date().toLocaleString()});
            if(st){ st.textContent='✅ Complete'; st.style.color=cssVar('--green'); }
            loadOverview();   // refresh history chart with the new data point
        }
    }catch(e){ if(st){ st.textContent='❌ '+e; st.style.color=cssVar('--red'); } }
    finally{ btn.disabled=false; btn.textContent=orig; }
}

// ─── Calendar (scheduled maintenance / notes) ──────────────────────────────
function escHtml(s){ const d=document.createElement('div'); d.textContent=(s==null?'':s); return d.innerHTML; }
function escAttr(s){ return String(s==null?'':s).replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }
const CAL_COLORS={ Maintenance:'--orange', Upgrade:'--accent', Reminder:'--purple', Note:'--text-dim' };
const CAL_MONTHS=['January','February','March','April','May','June','July','August','September','October','November','December'];
let calData={};
let calState=(()=>{ const d=new Date(); return {y:d.getFullYear(), m:d.getMonth()}; })();
let calModalDate=null;
function calFmt(y,m,d){ return y+'-'+String(m+1).padStart(2,'0')+'-'+String(d).padStart(2,'0'); }

function renderCalendar(){
    const grid=document.getElementById('calGrid'); if(!grid) return;
    document.getElementById('calTitle').textContent=CAL_MONTHS[calState.m]+' '+calState.y;
    const first=new Date(calState.y,calState.m,1).getDay();
    const days=new Date(calState.y,calState.m+1,0).getDate();
    const t=new Date(); const tStr=calFmt(t.getFullYear(),t.getMonth(),t.getDate());
    let html='';
    for(let i=0;i<first;i++) html+='<div class="cal-day empty"></div>';
    for(let d=1;d<=days;d++){
        const ds=calFmt(calState.y,calState.m,d);
        const ev=calData[ds]||[];
        const has=ev.length>0;
        const dot=has?'<span class="d-dot" style="background:var('+(CAL_COLORS[ev[0].type]||'--orange')+');"></span>':'';
        const cnt=ev.length>1?'<span class="d-cnt">'+ev.length+'</span>':'';
        const title=has?ev.map(e=>e.type+': '+e.text).join(' | '):'';
        html+='<div class="cal-day'+(has?' has':'')+(ds===tStr?' today':'')+'" title="'+escAttr(title)+'" onclick="openCalDay(\''+ds+'\')"><span class="d-num">'+d+'</span>'+dot+cnt+'</div>';
    }
    grid.innerHTML=html;
}
function calShift(n){ let m=calState.m+n,y=calState.y; if(m<0){m=11;y--;} if(m>11){m=0;y++;} calState={y,m}; renderCalendar(); }
function calToday(){ const d=new Date(); calState={y:d.getFullYear(),m:d.getMonth()}; renderCalendar(); }

function openCalDay(ds){
    calModalDate=ds;
    const dt=new Date(ds+'T00:00:00');
    document.getElementById('calModalDate').textContent='📅 '+dt.toLocaleDateString(undefined,{weekday:'long',year:'numeric',month:'long',day:'numeric'});
    document.getElementById('calText').value='';
    renderCalModalList();
    document.getElementById('calModal').classList.add('open');
    setTimeout(()=>{ const t=document.getElementById('calText'); if(t)t.focus(); },50);
}
function closeCalModal(){ document.getElementById('calModal').classList.remove('open'); }
function renderCalModalList(){
    const list=document.getElementById('calModalList');
    const ev=calData[calModalDate]||[];
    if(!ev.length){ list.innerHTML='<div class="cal-empty">Nothing scheduled. Add an item below.</div>'; return; }
    list.innerHTML=ev.map((e,i)=>{ const col=cssVar(CAL_COLORS[e.type]||'--text-dim');
        return '<div class="cal-item"><span class="ci-type" style="background:'+col+'22;color:'+col+';">'+escHtml(e.type)+'</span><span class="ci-text">'+escHtml(e.text)+'</span><button class="ci-del" title="Delete" onclick="calDelete('+i+')">🗑</button></div>';
    }).join('');
}
async function saveCalDate(){
    const events=calData[calModalDate]||[];
    const err=document.getElementById('calErr');
    try{
        const r=await fetch('/api/calendar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({date:calModalDate,events})});
        if(!r.ok) throw new Error('HTTP '+r.status);
        err.textContent='';
    }catch(e){ err.textContent='❌ Not saved: '+e.message; }
}
function calAdd(){
    const type=document.getElementById('calType').value;
    const text=document.getElementById('calText').value.trim();
    if(!text) return;
    if(!calData[calModalDate]) calData[calModalDate]=[];
    calData[calModalDate].push({type,text});
    document.getElementById('calText').value='';
    renderCalModalList(); renderCalendar(); saveCalDate();
}
function calDelete(i){
    if(!calData[calModalDate]) return;
    calData[calModalDate].splice(i,1);
    if(!calData[calModalDate].length) delete calData[calModalDate];
    renderCalModalList(); renderCalendar(); saveCalDate();
}

function baseOpts(extra){ return Object.assign({ responsive:true, maintainAspectRatio:false,
    plugins:{ legend:{ labels:{ color:tickColor(), boxWidth:12, font:{size:11} } } },
    scales:{ x:{ ticks:{color:tickColor(),font:{size:10}}, grid:{color:gridColor()} },
             y:{ ticks:{color:tickColor(),font:{size:10}}, grid:{color:gridColor()}, beginAtZero:true } } }, extra||{}); }

const slowest=nodes=>nodes.filter(n=>n.online&&n.ms!=null&&!n.in_maintenance&&!n.chart_hidden).sort((a,b)=>(b.ms||0)-(a.ms||0)).slice(0,16);
const respColor=n=>(n.ms||0)>100?cssVar('--yellow'):cssVar('--green');
const diskColor=d=>d.used_pct>=90?cssVar('--red'):(d.used_pct>=75?cssVar('--yellow'):cssVar('--green'));

// Servers up / down / in maintenance for each group, in the order of the server list
function groupCounts(nodes){
    const map=new Map();
    nodes.forEach(n=>{ const g=n.group||'Ungrouped'; if(!map.has(g))map.set(g,{up:0,down:0,maint:0});
        map.get(g)[n.in_maintenance?'maint':(n.online?'up':'down')]++; });
    return map;
}

// ─── Saved history ────────────────────────────────────────────────────────
const RANGE_NAMES={'5h':'the last 5 hours','24h':'the last 24 hours','7d':'the last 7 days','30d':'the last 30 days'};
function remembered(key,allowed,fallback){ const v=localStorage.getItem(key); return allowed.includes(v)?v:fallback; }
let histRange=remembered('noc_range',Object.keys(RANGE_NAMES),'24h');
let loadView=remembered('noc_load_view',['now','time'],'now');
let historyData=null;

function blockTime(h,i,long){
    const d=new Date((h.start+i*h.block_seconds)*1000), time=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
    return (long||h.block_seconds>3600)?d.toLocaleDateString([],{month:'short',day:'numeric'})+' '+time:time;
}

async function loadHistory(){
    const want=histRange;
    try{
        const r=await fetch('/api/history?range='+want); if(!r.ok) throw new Error('HTTP '+r.status);
        const h=await r.json();
        if(want===histRange) historyData=h;   // a slow answer for another period is dropped
    }catch(e){ console.warn('history load failed',e); }
}

// One strip per group: each block is a slice of time, red when something in the group was down
function renderUptime(){
    document.querySelectorAll('#rangePick button').forEach(b=>b.classList.toggle('on',b.dataset.range===histRange));
    document.querySelectorAll('#loadPick button').forEach(b=>b.classList.toggle('on',b.dataset.view===loadView));
    const h=historyData, nodes=(window._lastData||{}).nodes||[], counts=groupCounts(nodes);
    if(!h) return;
    const first=h.seen.indexOf(true);
    document.getElementById('upNote').textContent=first<0?'waiting for the first scan':(first>0?'recorded since '+blockTime(h,first,true):'');
    document.getElementById('upRows').innerHTML=h.groups.map(g=>{
        const c=counts.get(g.name)||{down:0};
        const blocks=g.down.map((names,i)=>{
            const cls=names.length?'bad':(h.seen[i]?'ok':'');
            const what=names.length?'Down: '+names.join(', '):(h.seen[i]?'all up':'not recorded');
            return '<i class="'+cls+'" title="'+escAttr(blockTime(h,i,true)+' to '+blockTime(h,i+1,true)+' · '+what)+'"></i>';
        }).join('');
        const col=c.down?'--red':(g.uptime_pct==null||g.uptime_pct>=99?'--green':'--yellow');
        return '<div class="up-row"><span class="up-name" title="'+escAttr(g.name)+'">'+escHtml(g.name)+'</span><span class="up-blocks">'+blocks+'</span><span class="up-pct" title="Average uptime of these servers over '+RANGE_NAMES[h.range]+'" style="color:var('+col+')">'+(g.uptime_pct==null?'—':g.uptime_pct+'%')+'<small>'+(c.down?c.down+' down now':'all up now')+'</small></span></div>';
    }).join('');
}

document.getElementById('rangePick').onclick=async e=>{
    const b=e.target.closest('button'); if(!b) return;
    histRange=b.dataset.range; localStorage.setItem('noc_range',histRange);
    await loadHistory(); renderUptime(); if(window._lastData) renderCharts(window._lastData);
};
document.getElementById('loadPick').onclick=e=>{
    const b=e.target.closest('button'); if(!b) return;
    loadView=b.dataset.view; localStorage.setItem('noc_load_view',loadView);
    renderUptime(); refreshChartTheme();
};

function renderNetBars(history){
    const h=history||[], max=Math.max(1,...h.map(t=>t.down||0));
    document.getElementById('netBars').innerHTML=h.map(t=>'<i style="height:'+Math.max(4,Math.round(100*(t.down||0)/max))+'%" title="'+escAttr((t.ts||'')+' · '+t.down+' Mbps down')+'"></i>').join('');
}

const chartSets={
    groups:d=>{ const g=[...groupCounts(d.nodes||[])], set=(label,k,color)=>({label,data:g.map(([,c])=>c[k]),backgroundColor:cssVar(color)});
        return { labels:g.map(([n])=>n), datasets:[set('Online','up','--green'),set('Down','down','--red'),set('Maintenance','maint','--accent')] }; },
    hosts:d=>{ const h=d.hosts||[]; return { labels:h.map(x=>x.name), datasets:[
        {label:'CPU %',data:h.map(x=>x.cpu),backgroundColor:cssVar('--orange')},{label:'RAM %',data:h.map(x=>x.ram),backgroundColor:cssVar('--purple')}] }; },
    load:()=>{ const h=historyData, line=(label,k,color)=>({label,data:h[k],borderColor:cssVar(color),backgroundColor:cssVar(color),borderWidth:2,pointRadius:0,pointHitRadius:8,tension:0.25});
        return { labels:h.cpu.map((_,i)=>blockTime(h,i)), datasets:[line('CPU %','cpu','--orange'),line('RAM %','ram','--purple')] }; },
    resp:d=>{ const s=slowest(d.nodes||[]); return { labels:s.map(n=>n.name), datasets:[{label:'ms',data:s.map(n=>n.ms),backgroundColor:s.map(respColor)}] }; },
    disk:d=>{ const s=d.disks||[]; return { labels:s.map(x=>x.name), datasets:[{label:'Used %',data:s.map(x=>x.used_pct),backgroundColor:s.map(diskColor)}] }; },
};
const CHART_IDS={groups:'chGroups',hosts:'chHosts',load:'chLoad',resp:'chResp',disk:'chDisk'};
const hasData=d=>({ groups:true, resp:true, hosts:loadView==='now'&&!!(d.hosts||[]).length, load:loadView==='time'&&!!historyData&&historyData.cpu.some(v=>v!=null), disk:!!(d.disks||[]).length });

function buildCharts(data){
    if(!window.Chart){ document.getElementById('chartNote').hidden=false; return; }
    const ticks={color:tickColor(),font:{size:10}}, grid={color:gridColor()}, has=hasData(data);
    // autoSkip off: every bar keeps its name
    const scales=(x,y)=>({ x:Object.assign({beginAtZero:true,ticks,grid},x), y:Object.assign({ticks:Object.assign({autoSkip:false},ticks),grid:{display:false}},y) });
    const pct={min:0,max:100}, noLegend={legend:{display:false}};
    const extra={
        groups:{ scales:scales({stacked:true,ticks:Object.assign({precision:0},ticks)},{stacked:true}) },
        hosts:{ scales:scales(pct) },
        load:{ indexAxis:'x', scales:{ x:{ticks:Object.assign({maxTicksLimit:5,maxRotation:0,callback(v){ const l=this.getLabelForValue(v); return historyData.block_seconds>3600?l.split(' ').slice(0,2).join(' '):l; }},ticks),grid:{display:false}}, y:Object.assign({ticks,grid},pct) } },
        resp:{ plugins:noLegend, scales:scales() },
        disk:{ scales:scales(pct), plugins:{ legend:{display:false}, tooltip:{ callbacks:{ label:c=>{ const d=((window._lastData||{}).disks||[])[c.dataIndex]||{};
            return ' '+d.used_pct+'% used'+(d.free_gb!=null?'  ·  '+d.free_gb+' GB free':'')+(d.total_gb!=null?' / '+d.total_gb+' GB':''); } } } } },
    };
    Object.keys(CHART_IDS).filter(k=>has[k]).forEach(k=>{
        charts[k]=new Chart(document.getElementById(CHART_IDS[k]),{ type:k==='load'?'line':'bar', data:chartSets[k](data),
            options:baseOpts(Object.assign({indexAxis:'y',datasets:{bar:{borderRadius:3,maxBarThickness:26}}},extra[k])) });
    });
    for(const k of ['disk','hosts','load']) document.getElementById(CHART_IDS[k]).hidden=!has[k];
    document.getElementById('diskEmpty').hidden=has.disk;
    document.getElementById('hostEmpty').hidden=has.hosts||has.load;
}

function destroyCharts(){ Object.keys(charts).forEach(k=>{ try{charts[k].destroy();}catch(e){} delete charts[k]; }); }
function refreshChartTheme(){ destroyCharts(); if(window._lastData) buildCharts(window._lastData); }

// Refresh the existing charts in place: rebuilding them replayed every grow-in animation on each refresh
function renderCharts(data){
    const has=hasData(data);
    if(!window.Chart||Object.keys(CHART_IDS).some(k=>has[k]!==!!charts[k])){ destroyCharts(); buildCharts(data); return; }
    for(const k in charts){
        const next=chartSets[k](data);
        charts[k].data.labels=next.labels;
        next.datasets.forEach((d,i)=>Object.assign(charts[k].data.datasets[i],d));
        charts[k].update('none');   // 'none' = no animation
    }
}

async function loadOverview(){
    try{
        const r=await fetch('/api/overview'); if(!r.ok) throw new Error('HTTP '+r.status);
        const data=await r.json();
        window._lastData=data; scanInterval=data.summary.scan_interval||30; countdown=scanInterval;
        renderKpis(data.summary,data.nodes);
        showProblemPopup(data.problems);
        renderSpeedTest(data.summary.internet);
        renderNetBars(data.summary.internet_history);
        await loadHistory();
        renderUptime();
        const cal=document.getElementById('calModal');   // only there when the calendar is turned on
        if(cal&&!cal.classList.contains('open')){ calData=data.calendar||{}; renderCalendar(); }
        renderCharts(data);
    }catch(e){ console.error('overview load failed',e); }
}

initTheme();
loadOverview();
startCountdown();
