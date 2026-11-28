"""Browser-source broadcast overlay (scorebug) served by ScoreReader at /overlay.

The page polls /overlay/data.json (the served fields plus the overlay settings) four times a second and
animates changes: a score slides out and the new one in, the scoring team's tab gets one light sweep and a
banner ("TOUCHDOWN", "GOAL", "TIMEOUT") wipes over the clock or slides out of the team tab. Down & distance
and other situation text fade out and back in. Every setting can also be given in the URL, so one PC can
serve differently styled overlays (/overlay?position=bottom&banner=tab&size=120&show_timeouts=0).

Dependency-free; the fonts are bundled in assets/fonts so it looks the same at a venue with no internet.
"""

DEFAULTS = {
    "banner": "over",          # over = wipe over the clock, tab = slide out of the scoring team's tab
    "position": "top",         # top | bottom
    "shape": "angled",         # angled | square | rounded
    "font": "barlow",          # barlow | oswald | archivo
    "size": 100,               # percent of the default size
    "text_color": "#FFFFFF",   # text on the team colours
    "show_clock": True,
    "show_period": True,
    "show_situation": True,    # down & distance, bonus, count …
    "show_play_clock": True,   # play clock (football) or shot clock (basketball)
    "show_timeouts": True,
    "show_possession": True,
    "show_banner": True,
}

# path: (group, label, type, apply) — merged into scorereader.SETTINGS
SETTINGS = {
    "overlay.banner": ("Overlay", "Score banner", "choice", "live"),
    "overlay.position": ("Overlay", "Position", "choice", "live"),
    "overlay.shape": ("Overlay", "Tab ends", "choice", "live"),
    "overlay.font": ("Overlay", "Typeface", "choice", "live"),
    "overlay.size": ("Overlay", "Size (%)", "int", "live"),
    "overlay.text_color": ("Overlay", "Text on team colours", "color", "live"),
    "overlay.show_clock": ("Overlay", "Show the clock", "bool", "live"),
    "overlay.show_period": ("Overlay", "Show the period", "bool", "live"),
    "overlay.show_situation": ("Overlay", "Show down & distance, bonus or count", "bool", "live"),
    "overlay.show_play_clock": ("Overlay", "Show the play clock or shot clock", "bool", "live"),
    "overlay.show_timeouts": ("Overlay", "Show timeouts left", "bool", "live"),
    "overlay.show_possession": ("Overlay", "Show possession", "bool", "live"),
    "overlay.show_banner": ("Overlay", "Show a banner on scores and timeouts", "bool", "live"),
}

CHOICES = {
    "overlay.banner": ["over", "tab"],
    "overlay.position": ["top", "bottom"],
    "overlay.shape": ["angled", "square", "rounded"],
    "overlay.font": ["barlow", "oswald", "archivo"],
}

# Labels the dashboard shows for the choices above.
CHOICE_LABELS = {
    "overlay.banner": {"over": "Wipes over the clock", "tab": "Slides out of the team tab"},
    "overlay.position": {"top": "Top centre", "bottom": "Bottom centre"},
    "overlay.shape": {"angled": "Angled", "square": "Square", "rounded": "Rounded"},
    "overlay.font": {"barlow": "Barlow Condensed", "oswald": "Oswald", "archivo": "Archivo Narrow"},
}

FONT_FILES = ("barlow-condensed-600.woff2", "barlow-condensed-700.woff2", "barlow-condensed-800.woff2",
              "oswald.woff2", "archivo-narrow.woff2")


def clamp_size(v) -> int:
    try:
        return max(40, min(250, int(v)))
    except (TypeError, ValueError):
        return 100


OVERLAY_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><title>ScoreReader overlay</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
@font-face{font-family:'Barlow Condensed';font-weight:600;src:url(/overlay/fonts/barlow-condensed-600.woff2) format('woff2')}
@font-face{font-family:'Barlow Condensed';font-weight:700;src:url(/overlay/fonts/barlow-condensed-700.woff2) format('woff2')}
@font-face{font-family:'Barlow Condensed';font-weight:800;src:url(/overlay/fonts/barlow-condensed-800.woff2) format('woff2')}
@font-face{font-family:'Oswald';font-weight:200 700;src:url(/overlay/fonts/oswald.woff2) format('woff2')}
@font-face{font-family:'Archivo Narrow';font-weight:400 700;src:url(/overlay/fonts/archivo-narrow.woff2) format('woff2')}
html,body{margin:0;height:100%;overflow:hidden;background:transparent}
body.bg{background:repeating-linear-gradient(90deg,transparent 0 9.2%,rgba(255,255,255,.2) 9.2% 9.45%),linear-gradient(180deg,#24502c,#2f6a37 55%,#285c30)}
#stage{position:absolute;left:0;top:0;width:1280px;height:720px;transform-origin:0 0}
.ov{--h:#C8102E;--a:#5B6770;--ink:#fff;--font:'Barlow Condensed';--cut:14px;--rad:0px;--sz:1;
  position:absolute;left:50%;top:28px;transform:translateX(-50%) scale(var(--sz));transform-origin:50% 0;
  font-family:var(--font),'Arial Narrow',Arial,sans-serif;color:var(--ink);display:flex;flex-direction:column;align-items:center;
  opacity:0;transition:opacity .4s}
.ov.ready{opacity:1}
.ov.bottom{top:auto;bottom:30px;transform-origin:50% 100%;flex-direction:column-reverse}
.bar{display:flex;align-items:stretch;height:58px;position:relative;z-index:2}
.tab{display:flex;align-items:center;position:relative;overflow:hidden}
.tab.h{background:var(--h);padding-left:18px;clip-path:polygon(0 0,100% 0,100% 100%,var(--cut) 100%);border-radius:var(--rad) 0 0 var(--rad)}
.tab.a{background:var(--a);padding-right:18px;clip-path:polygon(0 0,100% 0,calc(100% - var(--cut)) 100%,0 100%);border-radius:0 var(--rad) var(--rad) 0}
.nm{font-weight:700;font-size:28px;letter-spacing:.04em;min-width:96px;line-height:1;display:flex;flex-direction:column;gap:6px;white-space:nowrap}
.tab.h .nm{padding-right:14px}.tab.a .nm{text-align:right;align-items:flex-end;padding-left:14px}
.tos{display:flex;gap:3px}.tos i{width:13px;height:3px;background:currentColor}.tos i.u{opacity:.25}
.poss{position:absolute;top:50%;width:0;height:0;border-top:7px solid transparent;border-bottom:7px solid transparent;transform:translateY(-50%);transition:opacity .25s;opacity:0}
.tab.h .poss{right:72px;border-left:8px solid var(--ink)}
.tab.a .poss{left:72px;border-right:8px solid var(--ink)}
.sc{width:66px;height:100%;background:rgba(0,0,0,.22);position:relative;overflow:hidden;font-weight:800;font-size:40px}
.sc span{position:absolute;inset:0;display:grid;place-items:center;font-variant-numeric:tabular-nums;transition:transform .26s cubic-bezier(.3,.7,.2,1),opacity .22s}
.tab::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(255,255,255,.55),transparent);transform:translateX(-110%);pointer-events:none}
.tab.flash::after{animation:sweep .7s ease-out}
@keyframes sweep{to{transform:translateX(110%)}}
.ctr{background:#111;min-width:134px;padding:0 10px;box-sizing:border-box;text-align:center;display:flex;flex-direction:column;justify-content:center;color:#fff}
.ctr .k{font-weight:700;font-size:30px;line-height:1;font-variant-numeric:tabular-nums}
.ctr .q{font-weight:600;font-size:15px;color:#aaa;letter-spacing:.1em;margin-top:3px;white-space:nowrap}
.ctr.one .k{font-size:28px}
.tag{background:#fff;color:#111;font-weight:700;font-size:19px;padding:3px 16px;white-space:nowrap;transition:opacity .18s ease;position:relative;z-index:1;font-variant-numeric:tabular-nums}
.tag.fade,.tag.cover{opacity:0}
.tag .pc{color:#C8102E}
.tag .t+.pc{margin-left:10px}
.banner{position:absolute;top:0;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;white-space:nowrap;color:var(--ink);transition:clip-path .34s cubic-bezier(.2,.7,.2,1);pointer-events:none;clip-path:polygon(0 0,0 0,0 100%,0 100%)}
.banner .b1{font-weight:800;font-size:25px;letter-spacing:.06em;line-height:1}
.banner .b2{font-weight:600;font-size:14px;letter-spacing:.12em;opacity:.85;margin-top:3px}
.banner.over{z-index:3}.banner.tab{z-index:1;width:250px}.banner.tab .b1{font-size:30px}
.hide{display:none!important}
@media (prefers-reduced-motion: reduce){*,*::after{transition:none!important;animation:none!important}}
</style></head><body>
<div id="stage"><div class="ov" id="ov">
 <div class="bar" id="bar">
  <div class="tab h" id="tabH"><div class="nm"><span id="hN">HOME</span><span class="tos" id="hT"></span></div><i class="poss" id="hP"></i><div class="sc" id="hSc"><span>0</span></div></div>
  <div class="ctr" id="ctr"><div class="k" id="clk"></div><div class="q" id="per"></div></div>
  <div class="banner" id="ban"><span class="b1" id="b1"></span><span class="b2" id="b2"></span></div>
  <div class="tab a" id="tabA"><div class="sc" id="aSc"><span>0</span></div><i class="poss" id="aP"></i><div class="nm"><span id="aN">GUEST</span><span class="tos" id="aT"></span></div></div>
 </div>
 <div class="tag hide" id="tag"><span class="t" id="tagT"></span><span class="pc" id="pc"></span></div>
</div></div>
<script>
(function(){
const $=id=>document.getElementById(id);
const Q=new URLSearchParams(location.search);
const RM=matchMedia('(prefers-reduced-motion: reduce)').matches;
const FONTS={barlow:"'Barlow Condensed'",oswald:"'Oswald'",archivo:"'Archivo Narrow'"};
const TO_MAX={football:3,basketball:5,lacrosse:2};
let O={},D={},SPORT='',prev=null,lastBanner=0,ready=false;
if(Q.get('bg')==='1')document.body.classList.add('bg');
function opt(k){return Q.has(k)?Q.get(k):O[k];}
function on(k){const v=opt(k);return v===true||v===1||v==='1'||v==='true'||v==='on'||v==='yes';}
function hex(v,dflt){v=String(v||'').trim();if(/^[0-9a-f]{6}$/i.test(v))v='#'+v;return /^#[0-9a-f]{6}$/i.test(v)?v:dflt;}
function up(v){return String(v==null?'':v).toUpperCase();}
function sportOf(){const s=String(Q.get('sport')||SPORT||'').toLowerCase();
 for(const k of ['football','basketball','soccer','hockey','lacrosse','volleyball','baseball','softball'])if(s.includes(k))return k=='softball'?'baseball':k;
 if('down_distance' in D)return 'football';if('shot_clock' in D||'home_fouls' in D)return 'basketball';if('balls' in D||'inning' in D)return 'baseball';return s;}
function team(side){const p=side==='H'?'home':'guest';const n=D[p+'_abbr']||String(D[p+'_name']||(side==='H'?'HOME':'GUEST')).slice(0,8);return up(n);}
/* ---- look ---- */
function applyLook(){
 const ov=$('ov'),s=ov.style;
 s.setProperty('--h',hex(Q.get('home'),hex(D.home_color,'#C8102E')));
 s.setProperty('--a',hex(Q.get('guest'),hex(D.guest_color,'#5B6770')));
 s.setProperty('--ink',hex(opt('text_color'),'#FFFFFF'));
 s.setProperty('--font',FONTS[opt('font')]||FONTS.barlow);
 const sh=opt('shape');s.setProperty('--cut',sh==='angled'||!sh?'14px':'0px');s.setProperty('--rad',sh==='rounded'?'10px':'0px');
 s.setProperty('--sz',Math.max(40,Math.min(250,parseInt(opt('size'))||100))/100);
 ov.classList.toggle('bottom',opt('position')==='bottom');
}
function fit(){$('stage').style.transform='scale('+(innerWidth/1280)+')';}
addEventListener('resize',fit);fit();
/* ---- animations ---- */
function swapScore(box,val){
 const cur=box.lastElementChild;if(cur.textContent===String(val))return;
 if(RM||!ready){cur.textContent=val;return;}
 const nw=document.createElement('span');nw.textContent=val;nw.style.transform='translateY(100%)';nw.style.opacity='0';box.appendChild(nw);
 requestAnimationFrame(()=>requestAnimationFrame(()=>{cur.style.transform='translateY(-100%)';cur.style.opacity='0';nw.style.transform='translateY(0)';nw.style.opacity='1';}));
 setTimeout(()=>{while(box.children.length>1)box.firstElementChild.remove();},340);
}
function fadeSwap(el,fn){if(RM||!ready){fn();return;}el.classList.add('fade');setTimeout(()=>{fn();el.classList.remove('fade');},190);}
function flash(side){const t=side==='H'?$('tabH'):$('tabA');t.classList.remove('flash');void t.offsetWidth;t.classList.add('flash');}
let banT;
function banner(text,side){
 if(!on('show_banner'))return;
 const b=$('ban'),mode=opt('banner')==='tab'?'tab':'over',H=side==='H',tg=$('tag');
 const C=getComputedStyle($('ov')).getPropertyValue('--cut').trim()||'0px';
 b.className='banner '+mode;b.style.background=H?'var(--h)':'var(--a)';
 $('b1').textContent=text;$('b2').textContent=team(side);$('b2').classList.toggle('hide',mode!=='over');
 let shown,hidden;
 if(mode==='over'){const c=$('ctr');
  b.style.left=c.offsetLeft+'px';b.style.width=c.offsetWidth+'px';
  shown='polygon(0 0,100% 0,100% 100%,0 100%)';
  hidden=H?'polygon(0 0,0 0,0 100%,0 100%)':'polygon(100% 0,100% 0,100% 100%,100% 100%)';
  tg.classList.add('cover');
 }else{const w=250,tab=H?$('tabH'):$('tabA'),cut=parseFloat(C)||0;b.style.width=w+'px';
  if(H){b.style.left=(tab.offsetLeft-w+cut+2)+'px';shown='polygon('+C+' 0,100% 0,100% 100%,0 100%)';hidden='polygon(100% 0,100% 0,100% 100%,100% 100%)';}
  else{b.style.left=(tab.offsetLeft+tab.offsetWidth-cut-2)+'px';shown='polygon(0 0,100% 0,calc(100% - '+C+') 100%,0 100%)';hidden='polygon(0 0,0 0,0 100%,0 100%)';}}
 b.style.transition='none';b.style.clipPath=hidden;void b.offsetWidth;b.style.transition='';b.style.clipPath=shown;
 clearTimeout(banT);banT=setTimeout(()=>{b.style.clipPath=hidden;tg.classList.remove('cover');},3000);
}
/* ---- what each sport shows ---- */
function periodText(sp){const o=up(D.period_ordinal);
 if(sp==='baseball'){const h=D.inning_half==='top'?'▲ ':D.inning_half==='bottom'?'▼ ':'';return h+up(D.inning_ordinal||D.inning||'');}
 if(!o)return '';if(/OT|SO/.test(o))return o;
 return o+({football:' QTR',basketball:' QTR',lacrosse:' QTR',soccer:' HALF',hockey:' PER',volleyball:' SET'}[sp]||'');}
function sideArrow(h,a){return (on('show_possession')&&h?'◀ ':'')+'%'+(on('show_possession')&&a?' ▶':'');}
function situation(sp){const hp=D.home_poss==='1',ap=D.guest_poss==='1';let t='';
 if(sp==='football'){const parts=[];if(D.down_distance)parts.push(up(D.down_distance));if(D.ball_on&&D.ball_on!=='0')parts.push('BALL ON '+D.ball_on);t=parts.join(' · ');if(t)t=sideArrow(hp,ap).replace('%',t);}
 else if(sp==='basketball'){const hb=D.home_double_bonus==='1'?'DOUBLE BONUS':D.home_bonus==='1'?'BONUS':'',gb=D.guest_double_bonus==='1'?'DOUBLE BONUS':D.guest_bonus==='1'?'BONUS':'';
  const parts=[];if(hb)parts.push('◀ '+hb);if(D.home_fouls!==undefined&&D.home_fouls!=='')parts.push('FOULS '+D.home_fouls+'–'+(D.guest_fouls||0));if(gb)parts.push(gb+' ▶');t=parts.join(' · ');}
 else if(sp==='baseball'){const parts=[];if(D.balls!==undefined&&D.balls!=='')parts.push((D.balls||0)+'–'+(D.strikes||0));if(D.outs!==undefined&&D.outs!=='')parts.push(D.outs+' OUT');
  const b=[['on_first','1ST'],['on_second','2ND'],['on_third','3RD']].filter(([k])=>D[k]==='1').map(x=>x[1]);if(b.length)parts.push('ON '+b.join(', '));t=parts.join(' · ');}
 else if(D.home_shots!==undefined&&D.home_shots!==''){t='SHOTS '+D.home_shots+'–'+(D.guest_shots||0);}
 return t;}
function clockSlot(sp){if(sp==='football'&&D.play_clock!==undefined&&D.play_clock!==''){const n=parseInt(D.play_clock);return isNaN(n)?'':':'+String(n).padStart(2,'0');}
 if(sp==='basketball'&&D.shot_clock)return String(D.shot_clock);return '';}
function tos(el,n,max){el.innerHTML='';if(!max||isNaN(n)){el.classList.add('hide');return;}el.classList.toggle('hide',!on('show_timeouts'));
 for(let i=0;i<max;i++){const x=document.createElement('i');if(i>=n)x.className='u';el.appendChild(x);}}
/* ---- scoring banners ---- */
function label(sp,pts,side){
 if(sp==='football'){if(pts>=6)return 'TOUCHDOWN';if(pts===3)return 'FIELD GOAL';if(pts===2)return Date.now()-lastBanner<90000?'':'SAFETY';return '';}
 if(['soccer','hockey','lacrosse'].includes(sp))return pts===1?'GOAL':'';
 if(sp==='baseball')return pts===1?'RUN SCORES':pts+' RUNS SCORE';
 return '';}
function events(sp){if(!prev)return;
 for(const [k,side] of [['home_score','H'],['guest_score','A']]){const a=parseInt(prev[k]),b=parseInt(D[k]);
  if(!isNaN(a)&&!isNaN(b)&&b>a&&b-a<=8){flash(side);const l=label(sp,b-a,side);if(l){banner(l,side);lastBanner=Date.now();}}}
 for(const [k,side] of [['home_timeouts','H'],['guest_timeouts','A']]){const a=parseInt(prev[k]),b=parseInt(D[k]);
  if(!isNaN(a)&&!isNaN(b)&&b===a-1)banner('TIMEOUT',side);}}
/* ---- draw ---- */
let lastTag=null;
function render(){
 applyLook();const sp=sportOf();
 $('hN').textContent=team('H');$('aN').textContent=team('A');
 swapScore($('hSc'),D.home_score===undefined||D.home_score===''?0:D.home_score);
 swapScore($('aSc'),D.guest_score===undefined||D.guest_score===''?0:D.guest_score);
 const showC=on('show_clock')&&!!D.clock,per=on('show_period')?periodText(sp):'';
 $('clk').textContent=showC?D.clock:per;$('per').textContent=showC?per:'';
 $('per').classList.toggle('hide',!showC||!per);$('ctr').classList.toggle('hide',!showC&&!per);$('ctr').classList.toggle('one',!showC);
 $('hP').style.opacity=on('show_possession')&&D.home_poss==='1'?1:0;$('aP').style.opacity=on('show_possession')&&D.guest_poss==='1'?1:0;
 const max=TO_MAX[sp]||0;tos($('hT'),parseInt(D.home_timeouts),max);tos($('aT'),parseInt(D.guest_timeouts),max);
 const t=on('show_situation')?situation(sp):'',pc=on('show_play_clock')?clockSlot(sp):'';
 const key=t+'|'+pc,tg=$('tag');
 if(key!==lastTag){const was=lastTag,onlyClock=was!==null&&was.split('|')[0]===t;lastTag=key;
  const put=()=>{$('tagT').textContent=t;$('pc').textContent=pc;$('tagT').classList.toggle('hide',!t);tg.classList.toggle('hide',!t&&!pc);};
  if(onlyClock||tg.classList.contains('hide'))put();else fadeSwap(tg,put);}
 events(sp);
 prev=Object.assign({},D);
 if(!ready){ready=true;$('ov').classList.add('ready');}
}
/* ---- data ---- */
const demo=Q.get('demo')==='1';
const G={home_score:'21',guest_score:'14',clock_s:272,q:3,down:3,togo:7,ball:35,poss:'H',pc:25,home_timeouts:'3',guest_timeouts:'2',n:0};
function ord(n){return n+(['th','st','nd','rd'][n]||'th');}
function demoTick(){G.clock_s=Math.max(0,G.clock_s-1);G.pc=G.pc>0?G.pc-1:25;
 if(++G.n%6===0){const g=Math.floor(Math.random()*12)-2;G.togo-=g;G.ball=Math.max(1,Math.min(50,G.ball-g));
  if(G.n%30===0){if(G.poss==='H')G.home_score=String(+G.home_score+7);else G.guest_score=String(+G.guest_score+7);G.poss=G.poss==='H'?'V':'H';G.down=1;G.togo=10;G.ball=25;}
  else if(G.n%24===0){if(G.poss==='H')G.home_timeouts=String(Math.max(0,+G.home_timeouts-1));else G.guest_timeouts=String(Math.max(0,+G.guest_timeouts-1));}
  else if(G.togo<=0){G.down=1;G.togo=10;}else if(G.down<4)G.down++;else{G.poss=G.poss==='H'?'V':'H';G.down=1;G.togo=10;}
  G.pc=25;}
 return Object.assign({},D,{home_score:G.home_score,guest_score:G.guest_score,clock:Math.floor(G.clock_s/60)+':'+String(G.clock_s%60).padStart(2,'0'),
  period:String(G.q),period_ordinal:ord(G.q),down_distance:ord(G.down)+' & '+G.togo,ball_on:String(G.ball),play_clock:String(G.pc),
  home_timeouts:G.home_timeouts,guest_timeouts:G.guest_timeouts,home_poss:G.poss==='H'?'1':'0',guest_poss:G.poss==='H'?'0':'1',possession:G.poss});}
let fails=0;
async function poll(){
 try{const r=await fetch('/overlay/data.json',{cache:'no-store'});const j=await r.json();O=j.o||{};SPORT=demo?'football':(j.sport||'');
  const nd=j.d||{};D=demo?Object.assign({},nd,demoState||{}):nd;fails=0;}
 catch(e){fails++;}
 if(demo){demoState=demoTick();D=Object.assign({},D,demoState);}
 render();
}
let demoState=null;
poll();setInterval(poll,demo?1000:250);
})();
</script></body></html>
"""
