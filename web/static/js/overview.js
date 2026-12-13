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

const slowest=nodes=>nodes.filter(n=>!n.in_maintenance).sort((a,b)=>(b.ms||0)-(a.ms||0)).slice(0,16);
const respColor=n=>!n.online?cssVar('--red'):((n.ms||0)>100?cssVar('--yellow'):cssVar('--green'));
const diskColor=d=>d.used_pct>=90?cssVar('--red'):(d.used_pct>=75?cssVar('--yellow'):cssVar('--green'));

function buildCharts(data){
    if(!window.Chart){ document.getElementById('chartNote').hidden=false; return; }
    const s=data.summary, hist=data.metrics_history||[], nodes=data.nodes||[], disks=data.disks||[];
    const labels=hist.map(h=>h.ts);

    charts.status=new Chart(document.getElementById('chStatus'),{ type:'doughnut',
        data:{ labels:['Online','Offline','Maintenance'], datasets:[{ data:[s.online,s.offline,s.maintenance],
            backgroundColor:[cssVar('--green'),cssVar('--red'),cssVar('--accent')], borderWidth:0 }] },
        options:{ responsive:true, maintainAspectRatio:false, cutout:'62%',
            plugins:{ legend:{ position:'bottom', labels:{color:tickColor(),boxWidth:12,font:{size:11}} } } } });

    charts.cpuram=new Chart(document.getElementById('chCpuRam'),{ type:'line',
        data:{ labels, datasets:[
            { label:'CPU %', data:hist.map(h=>h.cpu_avg), borderColor:cssVar('--orange'), backgroundColor:'rgba(249,115,22,0.10)', tension:0.3, fill:true, spanGaps:true },
            { label:'RAM %', data:hist.map(h=>h.ram_avg), borderColor:cssVar('--purple'), backgroundColor:'rgba(168,85,247,0.10)', tension:0.3, fill:true, spanGaps:true } ] },
        options:baseOpts({ scales:{ x:{ticks:{color:tickColor(),font:{size:10}},grid:{color:gridColor()}}, y:{min:0,max:100,ticks:{color:tickColor(),font:{size:10}},grid:{color:gridColor()}} } }) });

    charts.online=new Chart(document.getElementById('chOnline'),{ type:'line',
        data:{ labels, datasets:[{ label:'Online', data:hist.map(h=>h.online), borderColor:cssVar('--green'),
            backgroundColor:'rgba(34,197,94,0.15)', stepped:true, fill:true }] },
        options:baseOpts({ scales:{ x:{ticks:{color:tickColor(),font:{size:10}},grid:{color:gridColor()}}, y:{beginAtZero:true,suggestedMax:(s.total||1),ticks:{stepSize:1,color:tickColor(),font:{size:10}},grid:{color:gridColor()}} } }) });

    const sorted=slowest(nodes);
    charts.resp=new Chart(document.getElementById('chResp'),{ type:'bar',
        data:{ labels:sorted.map(n=>n.name), datasets:[{ label:'ms', data:sorted.map(n=>n.online?n.ms:0),
            backgroundColor:sorted.map(respColor), borderWidth:0 }] },
        options:baseOpts({ indexAxis:'y', plugins:{legend:{display:false}} }) });

    if(disks.length){
        charts.disk=new Chart(document.getElementById('chDisk'),{ type:'bar',
            data:{ labels:disks.map(d=>d.name), datasets:[{ label:'Used %', data:disks.map(d=>d.used_pct),
                backgroundColor:disks.map(diskColor), borderWidth:0 }] },
            options:baseOpts({ indexAxis:'y',
                plugins:{ legend:{display:false}, tooltip:{ callbacks:{ label:(c)=>{ const d=((window._lastData||{}).disks||[])[c.dataIndex]||{};
                    return ' '+d.used_pct+'% used'+(d.free_gb!=null?'  ·  '+d.free_gb+' GB free':'')+(d.total_gb!=null?' / '+d.total_gb+' GB':''); } } } },
                scales:{ x:{min:0,max:100,ticks:{color:tickColor(),font:{size:10}},grid:{color:gridColor()}},
                         y:{ticks:{color:tickColor(),font:{size:10}},grid:{color:gridColor()}} } }) });
    }
    document.getElementById('diskEmpty').hidden=!!disks.length;
    document.getElementById('chDisk').hidden=!disks.length;
}

function destroyCharts(){ Object.keys(charts).forEach(k=>{ try{charts[k].destroy();}catch(e){} delete charts[k]; }); }
function refreshChartTheme(){ destroyCharts(); if(window._lastData) buildCharts(window._lastData); }

// Refresh the existing charts in place: rebuilding them replayed every grow-in animation on each refresh
function updateCharts(data){
    const s=data.summary, hist=data.metrics_history||[], labels=hist.map(h=>h.ts);
    const put=(c,lab,...sets)=>{ if(lab) c.data.labels=lab; sets.forEach((d,i)=>{ c.data.datasets[i].data=d; }); };
    put(charts.status,null,[s.online,s.offline,s.maintenance]);
    put(charts.cpuram,labels,hist.map(h=>h.cpu_avg),hist.map(h=>h.ram_avg));
    put(charts.online,labels,hist.map(h=>h.online));
    const sorted=slowest(data.nodes||[]);
    put(charts.resp,sorted.map(n=>n.name),sorted.map(n=>n.online?n.ms:0));
    charts.resp.data.datasets[0].backgroundColor=sorted.map(respColor);
    if(charts.disk){ const d=data.disks||[]; put(charts.disk,d.map(x=>x.name),d.map(x=>x.used_pct)); charts.disk.data.datasets[0].backgroundColor=d.map(diskColor); }
    Object.values(charts).forEach(c=>c.update('none'));   // 'none' = no animation
}
function renderCharts(data){
    // first draw, no Chart.js, or storage numbers appearing / disappearing: build; otherwise update in place
    if(!window.Chart||!charts.status||!!charts.disk!==!!(data.disks||[]).length){ destroyCharts(); buildCharts(data); }
    else updateCharts(data);
}

async function loadOverview(){
    try{
        const r=await fetch('/api/overview'); if(!r.ok) throw new Error('HTTP '+r.status);
        const data=await r.json();
        window._lastData=data; scanInterval=data.summary.scan_interval||30; countdown=scanInterval;
        renderKpis(data.summary,data.nodes);
        showProblemPopup(data.problems);
        renderSpeedTest(data.summary.internet);
        if(!document.getElementById('calModal').classList.contains('open')){ calData=data.calendar||{}; renderCalendar(); }
        renderCharts(data);
    }catch(e){ console.error('overview load failed',e); }
}

initTheme();
loadOverview();
startCountdown();
