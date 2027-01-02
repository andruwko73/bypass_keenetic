'use strict';
(()=>{
const icons={home:'M3 10 12 3l9 7v10h-6v-6H9v6H3Z',key:'M15 3a6 6 0 1 1-1 12l-2-1-2 2H7v3H4v2H2v-5l7-7a6 6 0 0 1 6-6Zm2 4v1',route:'M5 8a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5Zm14 13a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5ZM8 5.5h8a3.25 3.25 0 1 1 0 6.5H8a3.25 3.25 0 1 0 0 6.5h8',pulse:'M2 12h5l3-8 4 16 3-8h5',settings:'M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10M9 4h4v4H9zM14 10h4v4h-4zM6 16h4v4H6z',arr:'m9 6 6 6-6 6',back:'M20 12H4m7-7-7 7 7 7',down:'m6 9 6 6 6-6',more:'M5 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2Zm7 0a1 1 0 1 0 0 2 1 1 0 0 0 0-2Zm7 0a1 1 0 1 0 0 2 1 1 0 0 0 0-2Z',plus:'M12 4v16M4 12h16',clock:'M12 7v5l3 2M4 5v5H0m4 0a9 9 0 1 1 .8 7',check:'m5 12 4 4 10-10',shield:'M12 2 3.5 6v6q0 6 8.5 10 8.5-4 8.5-10V6Z M8 12l3 3 5-6',tg:'M3 11 21 4l-4 16-6-5-3 2v-4ZM8 13l8-5-5 7',yt:'M7 5h10q5 0 5 5v4q0 5-5 5H7q-5 0-5-5v-4q0-5 5-5Zm3 4 5 3-5 3Z',bot:'M4 8h16v12H4zM9 12v2m6-2v2M12 8V3h2M2 12v4m20-4v4M9 17h6',folder:'M3 6h6l2 2h10v12H3z',sync:'M4 10a8 8 0 0 1 14-4l2 3m0-5v5h-5m5 5a8 8 0 0 1-14 4l-2-3m0 5v-5h5',wifi:'M2 8Q12-1 22 8M5 12q7-6 14 0M8 16q4-4 8 0M12 20v-1',theme:'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18ZM12 3v18M15 5v14M18 7v10',box:'M4 5h16v15H4zM8 9h8M8 13h5M8 17h6',system:'M3 4h18v12H3zM7 21h10m-5-5v5M6 8l3 2-3 2m6 0h4',eye:'M2 12q10-15 20 0-10 15-20 0zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0',globe:'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18ZM3 12h18M12 3q-8 9 0 18 8-9 0-18Z',alert:'M12 3 2 21h20ZM12 10v4m0 3v.3',close:'M6 6l12 12M6 18 18 6',play:'m7 4 12 8-12 8Z',signal:'M4 20v-3M9 20v-7m5 7V9m5 11V5',info:'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18ZM12 11v6m0-10v.4'};
function ico(name,d=20){return '<svg aria-hidden="true" width="'+d+'" height="'+d+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.85"><path d="'+(icons[name]||icons.info)+'"/></svg>'}

Object.assign(icons,{paint:'M13 2C7 2 2 6 2 12c0 5 4 10 9 10 2 0 3-1 3-3l-1-2q-1-2 2-2h3c6 0 4-13-5-13ZM7 10h.5M11 6.5h.5M16 8h.5M7 15h.5',dots:'M5 12h.1M12 12h.1M19 12h.1',cpu:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',lock:'M7 10V7a5 5 0 1 1 10 0v3M5 10h14v11H5zM12 14v3',search:'M10 3a7 7 0 1 0 0 14 7 7 0 1 0 0-14ZM16 16l5 5',upload:'M4 15v5h16v-5M12 16V3m-5 5 5-5 5 5',edit:'m4 15 12-12 5 5-12 12-6 1zm10-10 5 5',list:'M8 5h13M8 12h13M8 19h13M3 5h.01M3 12h.01M3 19h.01',img:'M3 4h18v16H3zM3 17l5-5 4 4 4-6 5 6M8 8h.01',swap:'M3 7h17l-4-4M21 17H4l4 4',star:'M12 2l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z',trash:'M4 7h16M9 7V3h6v4M6 7l1 14h10l1-14m-8 4v6m4-6v6',sun:'M12 7a5 5 0 1 0 0 10 5 5 0 1 0 0-10ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',moon:'M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z',glass:'m12 2 10 6-10 6L2 8Zm-9 11 9 5 9-5M3 17l9 5 9-5',stop:'M6 6h12v12H6z',pause:'M8 5v14M16 5v14',time:'M12 2a10 10 0 1 0 0 20 10 10 0 1 0 0-20Zm0 5v5l4 2'})

const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)],esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),copy=o=>JSON.parse(JSON.stringify(o)),join=a=>a.join(''),uniq=a=>[...new Set(a)],val=id=>$('#'+id).value.trim(),checked=id=>$('#'+id).checked;
const app=$('#app'),modal=$('#modal'),view=$('#view'),sticky=$('#sticky'),review=$('#review');
const btn=(a,t,c='action',attr='')=>'<button type="button" class="'+c+'" data-a="'+a+'" '+attr+'>'+t+'</button>',ib=(a,i,t)=>btn(a,ico(i,21),'ib','aria-label="'+t+'" title="'+t+'"'),act=(a,t,i='',c='')=>btn(a,(i?ico(i,18):'')+t,'action '+c),primary=(a,t,i)=>act(a,t,i,'primary'),tx=(a,t)=>btn(a,t,'text'),gap='<div class="sp"></div>',two=(a,b)=>'<div class="two">'+a+b+'</div>',card=(t,p='')=>'<div class="card '+p+'">'+t+'</div>',pad=t=>card(t,'pad'),p=t=>'<p>'+t+'</p>',small=t=>'<span class="small">'+t+'</span>',chip=(t,c='')=>'<span class="chip '+c+'">'+t+'</span>',sec=(t,r='')=>'<div class="sec"><h2>'+t+'</h2>'+r+'</div>',title=(t,s='',r='')=>'<div class="heading"><div class="grow"><h1>'+t+'</h1>'+(s?p(s):'')+'</div>'+r+'</div>',note=(t,s='',r='')=>'<div class="note"><b>'+t+'</b>'+(s?p(s):'')+r+'</div>',tile=(i,c='')=>'<span class="tile '+c+'">'+ico(i,19)+'</span>',bar=(n,c='')=>'<div class="bar '+c+'"><i style="--percent:'+n+'%"></i></div>',flag=t=>'<span class="flag">'+t+'</span>',pair=(a,b)=>'<div class="pair">'+a+b+'</div>';
function row(a,i,t,s='',r='',c=''){const b=(i?(i.startsWith('<')?i:tile(i,c)):'')+'<span class="grow"><b>'+t+'</b>'+(s?small(s):'')+'</span>'+(r?'<span class="tail">'+r+'</span>':'')+(a?'<span class="chev">'+ico('arr',16)+'</span>':'');return a?btn(a,b,'line'+(c==='danger'?' danger':'')):'<div class="line datum">'+b+'</div>'}
const seg=(a,options,k)=>'<div class="seg">'+join(options.map((t,i)=>btn(a+':'+i,t,'','aria-pressed="'+(k===i)+'"')))+'</div>',field=(t,x)=>'<label class="field">'+t+x+'</label>',input=(id,v='',max=64,attr='')=>'<input id="'+id+'" value="'+esc(v)+'" maxlength="'+max+'" autocomplete="off" spellcheck="false" '+attr+'>',sel=(id,names,n=0)=>'<select id="'+id+'">'+join(names.map((t,k)=>'<option value="'+k+'" '+(n===k?'selected':'')+'>'+esc(t)+'</option>'))+'</select>',check=(id,t,v=false,cls='')=>'<label class="check"><input type="checkbox" class="'+cls+'" id="'+id+'" '+(v?'checked':'')+'>'+t+'</label>';
const pro=['Vless 1','Vless 2','Vmess','Trojan','Hysteria2','Shadowsocks'],files=['vless.txt','vless-2.txt','vmess.txt','trojan.txt','hysteria2.txt','shadowsocks.txt'],modes=['Простой','Сложный','Только веб'];
const nav=[['home','Обзор','home'],['keys','Ключи','key'],['lists','Списки','route'],['log','Журнал','pulse'],['more','Ещё','dots']];
function toast(t){clearTimeout(toastTimer);$('#notice').textContent=t;toastTimer=setTimeout(()=>$('#notice').textContent='',3600)}
function sheet(t,body){if(!modal.open)prevFocus=document.activeElement;modal.innerHTML='<div class="dhead"><h2 id="dialog-title">'+t+'</h2>'+ib('close','close','Закрыть')+'</div><div class="dbody">'+body+'<div id="err" role="alert" class="err"></div></div>';if(!modal.open)modal.showModal();modal.scrollTop=0;modal.querySelector('.dhead button').focus({preventScroll:true})}
function close(){if(modal.open)modal.close();modal.innerHTML='';if(prevFocus?.isConnected)prevFocus.focus({preventScroll:true})}
function error(t){if($('#err')){$('#err').textContent=t;$('#err').scrollIntoView({block:'nearest'})}else toast(t)}
function ask(t,s,label,fn,risk=false){confirmAction=fn;sheet(t,p(s)+gap+act('yes',label,'',risk?'risk':'primary')+act('close','Отмена'))}

const themes=['Тёмная','Светлая','Liquid Glass'],roles=['Заголовки','Основной текст','Подписи','Ссылки и действия'],cssRoles=['--h','--fg','--sub','--accent'],defaults=[['#f5fbff','#e8f2fb','#abbccf','#6ae6ca'],['#102035','#192d40','#445870','#00675c'],['#f0f8ff','#e6f2ff','#c4d3ed','#93eaff']],storageKey='bk.mini.appearance.v1',presetBg='radial-gradient(ellipse at 78% 10%,#efa88b,transparent 52%),linear-gradient(140deg,#4c2d7d,#246686 45%,#102131)';
const newTheme=()=>({mode:0,colors:copy(defaults),shade:55,trans:0,photo:'',remember:false});
function loadTheme(){try{let t=JSON.parse(localStorage.getItem(themeKey));if(t&&[0,1,2].includes(t.mode)&&[t.shade,t.trans].every(v=>Number.isInteger(v)&&v>=0&&v<=100)&&Array.isArray(t.colors)&&t.colors.length===3&&t.colors.every(a=>a.length===4&&a.every(c=>/^#[0-9a-f]{6}$/i.test(c)))&&(!t.photo||t.photo==='preset'||/^data:image\/webp;base64,[A-Za-z0-9+/=]{1,1400000}$/.test(t.photo)))return t}catch{}return newTheme()}
let theme=newTheme(),role=0,themeKey='';
const rgb=c=>[1,3,5].map(i=>parseInt(c.slice(i,i+2),16)),lum=c=>rgb(c).reduce((s,x,i)=>s+[.2126,.7152,.0722][i]*(x<=10?x/3294.6:Math.pow((x/255+.055)/1.055,2.4)),0),contrast=(a,b)=>(Math.max(lum(a),lum(b))+.05)/(Math.min(lum(a),lum(b))+.05);
function adjust(c,m){const bg=['#324653','#c4dfe2','#414f68'][m];for(let i=0;i<=100;i++){let x='#'+rgb(c).map(v=>Math.round(v+((m===1?0:255)-v)*i/100).toString(16).padStart(2,'0')).join('');if(contrast(x,bg)>=4.5)return x}return m===1?'#000000':'#ffffff'}
function paint(t){const m=t.mode;for(let el of [app,modal]){el.classList.toggle('light',m===1);el.classList.toggle('glass',m===2);el.classList.toggle('photo',!!t.photo);el.dataset.theme=['dark','light','glass'][m];cssRoles.forEach((v,i)=>el.style.setProperty(v,adjust(t.colors[m][i],m)));el.style.setProperty('--veil',t.shade/100);el.style.setProperty('--p',.96-.006*t.trans);el.style.setProperty('--q',.96-.006*t.trans)}
 $('.wall').style.backgroundImage=t.photo==='preset'?presetBg:t.photo?'url("'+t.photo+'")':'';
 if(screen==='theme'&&$('#chosen')&&themeDraft){const c=t.colors[m][role],a=adjust(c,m);$('#chosen').innerHTML=esc(c.toUpperCase())+(a!==c?' → '+a.toUpperCase()+' · усилен контраст':' · без коррекции');$('#custom').value=c;$('#shadeOut').textContent=t.shade+' %';$('#transOut').textContent=t.trans+' %';$$('.swatch').forEach(b=>{b.setAttribute('aria-pressed',b.dataset.value===c);b.innerHTML=b.dataset.value===c?ico('check'):''})}}
function themeUI(){const t=themeDraft,m=t.mode,c=t.colors[m][role],palette=uniq([defaults[m][role],...(m===1?['#002d44','#075947','#214f99','#503783','#8c2948']:['#ffffff','#8befd7','#9ccaff','#d0b7ff','#ffca9d'])]);sticky.innerHTML=act('cancelTheme','Отменить')+primary('saveTheme','Применить','check');
return title('Оформление','Только для Mini App на этом устройстве')+'<div class="themes">'+join(themes.map((n,i)=>btn('theme:'+i,ico(['moon','sun','glass'][i],23)+n,'','aria-pressed="'+(i===m)+'"')))+'</div>'+sec('Свой фон',tx('jumpInk','Оттенки текста '+ico('down',15)))+pad('<input hidden id="photo" type="file" accept="image/jpeg,image/png,image/webp">'+btn('photo','<span class="tile">'+ico('img',24)+'</span><span class="grow"><b>'+(t.photo?'Выбрать другое фото':'Выбрать своё фото')+'</b>'+small('JPEG, PNG или WebP · до 20 МБ')+'</span>'+ico('upload',20),'uploadArea')+(t.photo?'<div class="preview" '+(t.photo==='preset'?'style="background-image:'+presetBg+'"':'')+'>'+(t.photo==='preset'?'':('<img src="'+t.photo+'" alt="Выбранное фото">'))+'</div>'+pair(tx('removePhoto','Удалить фон'),t.photo==='preset'?small('Пример фона'):small('Локальный файл'))+(t.photo!=='preset'?check('remember','Хранить фото на этом устройстве',t.remember)+p('Без этой отметки фон исчезнет при перезагрузке страницы. Для общего устройства оставьте отметку снятой.'):''):pair(small('Останется на устройстве'),tx('example','Пример фона')))+
 field(pair('Затемнение фона','<output id="shadeOut">'+t.shade+' %</output>'),'<input id="shade" type="range" min="0" max="100" value="'+t.shade+'">')+field(pair('Прозрачность блоков','<output id="transOut">'+t.trans+' %</output>'),'<input id="trans" type="range" min="0" max="100" value="'+t.trans+'">')+p('Затемнение видно на фото и в Liquid Glass. Под текстом остаётся защитная подложка.')+tx('resetSliders','Вернуть 55 % и 0 %'))+'<div id="inkSection">'+sec('Оттенки текста',tx('jumpBg','К фону ↑'))+pad('<div class="sample"><div><h2>Keenetic</h2>Основной текст<p>Подпись к статусу</p></div><span class="accent">Подробнее '+ico('arr',14)+'</span></div>')+pair(small('Палитра · '+themes[m]),tx('resetRole','Вернуть цвет'))+pad(field('Элемент интерфейса',sel('role',roles,role))+'<div class="swatches">'+join(palette.map(x=>btn('color:'+x,'','swatch','data-value="'+x+'" aria-label="Цвет '+x+'" aria-pressed="'+(x===c)+'" style="--c:'+x+';--ci:'+(lum(x)>.3?'#101828':'#ffffff')+'"')))+'</div><div class="filter">'+field('Свой оттенок','<input id="custom" type="color" value="'+c+'">')+field('Код HEX',input('hex',c,7))+'</div><div class="small" id="chosen"></div>'+p('У каждой темы своя палитра. Слишком близкие к фону оттенки корректируются. Цвета предупреждений сохраняются.')+tx('resetPalette','Сбросить палитру этой темы'))+'</div>'+gap+act('resetTheme','Вернуть исходное оформление','sync')+p('Изменения видны сразу. Нажмите «Применить», чтобы их сохранить.')}
function redrawTheme(mark=true){dirty=dirty||mark;const focus=document.activeElement,token=focus?.dataset?.a;render();paint(themeDraft);(focus?.id?document.getElementById(focus.id):token?view.querySelector('[data-a="'+token+'"]'):null)?.focus({preventScroll:true})}
function chooseColor(c,update=true){if(!/^#[\da-f]{6}$/i.test(c))return;themeDraft.colors[themeDraft.mode][role]=c.toLowerCase();if(update)$('#hex').value=c;dirty=true;paint(themeDraft)}
let photoVersion=0;
async function photo(file){const id=++photoVersion;if(!file)return;let t=themeDraft;if(file.size>20*1024*1024||!['image/png','image/jpeg','image/webp'].includes(file.type))return toast('Нужен JPEG, PNG или WebP до 20 МБ');try{const im=await createImageBitmap(file),canvas=document.createElement('canvas');let r=Math.min(1,2560/Math.max(im.width,im.height),Math.sqrt(2560*1600/(im.width*im.height)));let out='';for(let n=0;n<4&&!out;n++,r*=.75){canvas.width=Math.max(1,Math.floor(im.width*r));canvas.height=Math.max(1,Math.floor(im.height*r));canvas.getContext('2d').drawImage(im,0,0,canvas.width,canvas.height);for(let q of [.87,.72,.54]){let v=canvas.toDataURL('image/webp',q);if(v.startsWith('data:image/webp;base64,')&&v.length<=1398100){out=v;break}}}im.close();if(!out)throw Error();if(t!==themeDraft||id!==photoVersion)return;t.photo=out;t.remember=false;redrawTheme();toast('Фото подготовлено локально')}catch{toast('Не удалось подготовить изображение. Выберите другое.')}}
function saveTheme(){if(!/^#[0-9a-f]{6}$/i.test(val('hex')))return toast('Проверьте код цвета, например #66DDFF');theme=copy(themeDraft);let ok=true;try{let local=copy(theme);if(!local.remember&&local.photo!=='preset')local.photo='';localStorage.setItem(themeKey,JSON.stringify(local))}catch{ok=false}dirty=false;go('','back');toast(ok?'Оформление применено':'Настройки действуют до перезагрузки страницы')}


const protocols=['vless','vless2','vmess','trojan','hysteria2','shadowsocks'];
const modeKeys=['simple','advanced','web_only'];
const commands=['restart_services','update','rollback_update','dns_on','dns_off','reboot','remove'];
const cmdLabels=['Перезапустить сервисы','Обновить программу','Откатить обновление','Включить DNS Override','Выключить DNS Override','Перезагрузить роутер','Удалить компоненты'];
const profileIds=['youtube_vless2_rest_vless','all_vless','all_vless2'];
const profiles=['YouTube → Vless 2, остальные → Vless 1','Все сервисы → Vless 1','Все сервисы → Vless 2'];
const labels={priority:'У адреса есть приоритет маршрута. Измените назначение сервиса или оставьте его как есть.',reserve:'Недостаточно свободной памяти для этой операции. Дождитесь завершения фоновых задач.',readonly:'В домашней панели откройте «Быстрый старт → Mini App → Разрешить изменения владельцу». Затем снова откройте /mini в Telegram.',mode:'Недоступно в этом режиме.',session:'Сеанс завершён. Снова откройте /mini в личном чате.',launch:'Откройте /mini в личном чате текущего бота.',pair:'Сначала привяжите владельца через /mini и домашнюю панель.',disabled:'Владелец отключил Mini App.',origin:'Проверьте адрес HTTPS и настройки прокси.',replay:'Ссылка уже использована. Откройте Mini App заново.',confirmation:'Подтвердите этот запрос в Mini App.',memory:'Сработала защита памяти. Операция не запущена. Проверьте ресурсы роутера.',maintenance:'Идёт обслуживание. Запись временно закрыта.',busy:'Выполняется другая операция.',changed:'Состояние изменилось. Обновите раздел и проверьте выбор заново.',expired:'Срок подтверждения истёк. Сверьте состояние.',invalid:'Проверьте поля и допустимые значения.',slow:'Слишком много запросов. Повторите позже.',unknown:'Итог не подтверждён. Сверьте состояние перед повтором.',failed:'Программа отклонила действие. Проверьте состояние в локальной панели.',unavailable:'Сервис временно недоступен.',partial:'Маршрут изменён. Проверка не добавлена.',network:'Нет связи. После подключения перечитайте состояние.',limit:'Превышен размер запроса или ответа.'};
const display=p=>pro[protocols.indexOf(p)]||(p==='none'?'Без прокси':p==='direct'?'Напрямую':'—'), mb=x=>x==null?'—':Math.round(x/1024),stamp=x=>x?new Date(x*1000).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}):'Нет данных';
let csrf='',alive=false,screen='home',trail=[],themeDraft=null,dirty=false,toastTimer,prevFocus,confirmAction;
let info={},data={},operation={},selection=0,file=0,tab=0,sort=0,filter=0,search='',offset=0,epoch=0;
let reading=null,refreshTimer,working=false,actionId='',watchTimer,logFilter=0,logOrigin=0,stale=false;
const proto=()=>protocols[selection],advanced=()=>info.mode==='advanced',currFile=()=>files[file];
let listPage=0,approval='';
function lock(message){
 alive=false;csrf='';theme=newTheme();paint(theme);photoVersion++;epoch++;reading?.abort();clearTimeout(refreshTimer);clearTimeout(watchTimer);close();
 info={};data={};operation={};dirty=false;actionId='';themeDraft=null;pending=summary=confirmAction=null;approval='';awaiting=false;
 $('#header').innerHTML=$('#nav').innerHTML=sticky.innerHTML=$('#notice').textContent='';
 view.innerHTML='<div class="lockpage">'+tile('lock')+gap+title('Bypass Keenetic')+note('Доступ к Mini App',esc(message))+'</div>'
}
async function api(path,body,signal){
 const transport=new AbortController(),deadline=setTimeout(()=>transport.abort(),15000);
 if(signal)signal.addEventListener('abort',()=>transport.abort(),{once:true});
 try{
  let r=await fetch('/mini/v1/'+path,{method:body?'POST':'GET',credentials:'same-origin',
   cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',signal:transport.signal,
   headers:{'X-BK':'1','X-BK-Origin':location.origin,'X-BK-CSRF':csrf,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});
  const value=await r.json();
  if(!r.ok||value.error){
   const code=value.error||'unavailable';
   if(r.status===401||code==='disabled'||code==='csrf'){forgetReload();lock(labels[code]||labels.session)}
   throw new Error(code)
  }
  return value
 }catch(e){if(e.message in labels)throw e;throw new Error('network')}
 finally{clearTimeout(deadline)}
}
function message(e){return labels[e.message]||labels.unavailable}
function discard(fn){if(!dirty)return fn();ask('Выйти без сохранения?','Изменения в этом разделе будут потеряны.','Выйти',()=>{dirty=false;close();fn()},true)}
function go(next,mode='push'){
 if(!alive)return;
 discard(()=>{
  let y=0;
  if(mode==='push'&&screen!==next)trail.push([screen,view.scrollTop]);
  if(mode==='root')trail=[];
  if(mode==='back')[next,y]=trail.pop()||['home',0];
  if(screen==='theme'){themeDraft=null;photoVersion++;paint(theme)}
  if(next==='theme')themeDraft=copy(theme);
  screen=next;close();clearTimeout(toastTimer);$('#notice').textContent='';refresh(true,y);
 })
}
function requestPath(){
 const params=new URLSearchParams({type:proto()});
 switch(screen){
 case 'home':case 'bot':case 'mode':return 'overview';
 case 'keys':
  if(!advanced())return 'overview';
  if(tab===2)return 'subscriptions?'+params+'&offset='+offset;
  if(tab===1){params.set('q',search);params.set('sort',['original','tg','yt','score','ts'][sort]);params.set('batch','1')}
  return 'pools?'+params;
 case 'checks':return 'checks?offset='+offset;
 case 'lists':case 'routes':case 'move':return 'routes';
  case 'cross':return 'overlaps';
 case 'editor':return 'list?list_name='+currFile()+'&page='+listPage;
 case 'log':return 'journal';
 case 'diag':return 'diagnostics';
 case 'more':case 'theme':return '';
 default:return screen
 }}
function schedule(){
 clearTimeout(refreshTimer);
 if(!alive||document.hidden)return;
 const active=operation.running||operation.checking||data.running&&screen==='diag';
 const health=screen==='health'?data:screen==='home'?info.health:null;
 const pendingHealth=health?.stale&&health?.refreshing&&!health.failed;
 refreshTimer=setTimeout(()=>{if(!modal.open&&!dirty&&!working)refresh(false);else schedule()},pendingHealth?3000:active?5500:60000)
}
async function refresh(fresh=false,y=0,overview=null){
 if(!alive)return;
 if(!fresh&&(reading||dirty||modal.open||working||['theme','editor','move','cross'].includes(screen)||document.hidden)){schedule();return}
 const seq=++epoch;
 reading?.abort();const req=reading=new AbortController(),path=requestPath();
 if(fresh){data={};sticky.innerHTML='';chromeUI();view.innerHTML=p('Загрузка…');view.focus({preventScroll:true})}
 try{
  if(!fresh&&(operation.running||operation.checking)&&!['home','health','diag'].includes(screen)){
   const progress=await api('operations',undefined,req.signal);
   if(seq!==epoch||!alive||dirty||modal.open)return;
   operation=progress;
   if(progress.running||progress.checking){render();return}
  }
  let result=overview??(path?await api(path,undefined,req.signal):{});
  if(seq!==epoch||!alive||dirty||modal.open)return;
  if(screen==='keys'&&tab===1&&path.startsWith('pools?')){
   const indices=new Set(result.rows.map(o=>o.index));
   while(result.rows.length<result.count){
    const next=await api(path+'&offset='+result.rows.length,undefined,req.signal);
    if(seq!==epoch||!alive||dirty||modal.open||req.signal.aborted)return;
    if(next.revision!==result.revision||next.sequence!==result.sequence||next.count!==result.count||
       !next.rows.length||next.rows.some(o=>indices.has(o.index)))throw new Error('changed');
    for(const o of next.rows){indices.add(o.index);result.rows.push(o)}
   }
   if(indices.size!==result.count||result.rows.length!==result.count)throw new Error('changed')
  }
  if(path==='overview'){info=result;operation=info.operation}
  if(!fresh&&path!=='overview'&&(operation.running||operation.checking)){
   operation=await api('operations',undefined,req.signal);
   if(seq!==epoch||!alive||dirty||modal.open)return
  }
  const focusQuery=!fresh&&document.activeElement?.id==='query',caret=focusQuery?$('#query').selectionStart:0;
  data=result;stale=false;render();
  if(focusQuery&&$('#query')){$('#query').focus({preventScroll:true});$('#query').setSelectionRange(caret,caret)}
  if(fresh)view.scrollTop=y
 }catch(e){
  if(seq!==epoch||!alive)return;
  stale=true;
  if(fresh)view.innerHTML=note('Нет свежих данных',message(e),act('reload','Перечитать','sync'));
  else {toast(message(e));if(screen==='home'){const badge=$('#online');if(badge){badge.classList.remove('pos');badge.textContent='Нет свежих данных'}}}
  chromeUI()
 }finally{if(seq===epoch){reading=null;schedule()}}
}
function chromeUI(){
 const area=screen==='commands'&&trail[0]?.[0]==='home'?'home':trail[0]?.[0]==='more'?'more':({editor:'lists',routes:'lists',move:'lists',cross:'lists',checks:'keys',calls:'log',health:'log'})[screen]||(nav.some(x=>x[0]===screen)?screen:'more');
 $('#header').innerHTML=(trail.length?ib('back','back','Назад'):ib('reload','sync','Обновить'))+'<div class="grow"><b>Bypass Keenetic</b><span class="demo">'+(stale?'Снимок устарел':info.write?'Управление':'Только просмотр')+' · '+(modes[modeKeys.indexOf(info.mode)]||'Mini App')+'</span></div>'+ib(screen==='theme'?'back':'go:theme',screen==='theme'?'close':'paint',screen==='theme'?'Закрыть':'Оформление');
 $('#nav').innerHTML=join(nav.map(([a,t,i])=>btn('nav:'+a,ico(i,21)+t,'',a===area?'aria-current="page"':'')))
}
const mutating=new Set('local import enterKey enterPool enterSub remove start mode cmd proxyAlt proxy proxySet apply delete clear renew unsubscribe resume all probe stopProbe checkAdd checkSave checkDelete checksList save addSet dropSet append removeSet move resolve keepIp assign profile preset newDiag saveDiag run dropDiag cancelDiag toggleCalls toggleProxy'.split(' '));
const requiresWrite=a=>mutating.has((a||'').split(':')[0]);
function render(){
 const y=view.scrollTop;chromeUI();sticky.innerHTML='';
 const task=operation.running?note('Сервисная команда',esc(cmdLabels[commands.indexOf(operation.command)]||'Выполнение')+' · '+(operation.progress||0)+' %',bar(operation.progress||0)):operation.checking?note('Проверка ключей',(operation.checked||0)+' из '+(operation.total||0),tx('stopProbe','Остановить')):operation.paused?note('Проверка приостановлена',(operation.checked||0)+' из '+(operation.total||0)+' · продолжится при освобождении ресурсов',tx('resume','Продолжить')):'';
 const readHint=!info.write&&!['theme','log','more','access','home'].includes(screen)?note('Только просмотр',labels.readonly):'';
 view.innerHTML=(screen==='theme'?'':task)+readHint+pages[screen]();
 if(!info.write)for(const b of document.querySelectorAll('#view button,#sticky button')){
  if(requiresWrite(b.dataset.a)){b.disabled=true;b.title=labels.readonly}
 }
 if(!info.write&&$('#editor'))$('#editor').readOnly=true;
 if(screen==='theme')paint(themeDraft);
 view.scrollTop=y
}
function serviceIcon(o){
 const fallback=esc((o.label||'?').slice(0,2).toUpperCase());
 const image=/^[a-z0-9_]+$/.test(o.icon||'')?'<img width="25" height="25" alt="" src="/icons/'+o.icon+'.png">':'';
 return '<span class="tile service-icon" aria-hidden="true">'+(image||fallback)+'</span>'
}
document.addEventListener('error',e=>{
 if(e.target.matches?.('.service-icon img')){
  const tile=e.target.parentElement;
  tile.textContent=(tile.closest('.probe')?.getAttribute('aria-label')||tile.closest('.line')?.querySelector('b')?.textContent)?.slice(0,2).toUpperCase()||'•'
 }
},true);
function routeView(o){
 const own=o.specific_protocols??o.complete_protocols??[];
 const split=own.length>1;
 const target=own.length===1?own[0]:null;
 const shared=o.specific_protocols?protocols.filter(k=>o.matches?.[k]>0&&!own.includes(k)):[];
 const label=split?'Частично':target?display(target):shared.length?'Только общие адреса':o.complete_protocols?'Не назначен':'Нет данных';
 return {own,split,target,shared,label}
}
function routeSummary(o){
 const {own,split,shared,label}=routeView(o);
 if(!own.length)return shared.length?'Совпадают только общие адреса. Маршрут не определён.':label;
 const counts=own.map(k=>display(k)+(o.total?' · '+o.matches[k]+' из '+o.total:'')).join(', ');
 return (split?'Частично. Адреса сервиса в нескольких списках. ':'')+counts+
  (shared.length?'. Только общие адреса в других списках ('+shared.map(display).join(', ')+')':'')
}
function routeRow(o){
 const {own,split,target,label}=routeView(o);
 return row('route:'+o.id,serviceIcon(o),esc(o.label),split?own.map(display).join(', '):'',chip(label,target?'pos':split?'warn':''))
}
function memoryNotice(h,detail=false){
 if(h.failed)return note('Состояние памяти не обновлено','Откройте ресурсы роутера ещё раз.');
 if(h.stale&&h.refreshing)return small('Обновляем показатели роутера…');
 if(h.policy==='unknown')return note('Нет замера памяти','Изменения приостановлены до получения свежих данных.');
 if(h.policy==='limited'&&detail)return note('Ограничена нагрузка','Настройки доступны. Обновление, импорт и массовые проверки требуют больше свободной памяти.');
 if(h.memory==='warning'&&!h.pressure&&detail)return small('Выполняется очистка памяти. Управление доступно.');
 if(h.memory==='economy'&&detail)return note('Экономия памяти',h.background_rss?
  'Программа ограничивает фоновые задачи по расходу памяти процессов.':
  'Ресурсоёмкие проверки работают в экономичном режиме.');
 if(!h.pressure)return '';
 const why=h.memory==='danger'?'Сработал критический порог памяти.':'Сработал порог защиты памяти.';
 return note('Защита памяти',why+' Доступно '+mb(h.available_kb)+' МБ.'+
   (info.write?' Изменения временно недоступны.':''))
}
function botState(){return info.polling&&info.ready?'Работает':info.ready?'Опрос не подтверждён':'Запуск не подтверждён'}
let proxyAlternative=null;
function proxySwitch(){
 const paused=info.proxy_paused, label=info.proxy_mode==='telegram_only'?'Только Telegram':paused?'Включить прокси':'Выключить прокси';
 return btn('toggleProxy','<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 2v9M6.5 5.5a9 9 0 1 0 11 0"/></svg>'+label,
  'proxy-switch'+(paused?' off':''),'aria-label="'+label+'"'+(typeof paused!=='boolean'||!info.revision?' disabled':''))
}
function home(){
 let h=info.health||{},n=h.total_kb?Math.round(h.used_kb*100/h.total_kb):0;
 const recent={accepted:'Запрос принят. Проверьте ход выполнения.',partial:'Изменения применены частично. Проверьте состояние.',failed:'Не удалось выполнить команду.',unknown:'Итог не подтверждён. Проверьте состояние перед повтором.'}[info.last_action];
 return (info.action_busy?note('Выполняется команда Mini App','Дождитесь завершения. Повторять действие не нужно.')+gap:recent?note('Последняя команда Mini App',recent)+gap:'')+'<div class="hero">'+pair('<div><span id="online" class="chip pos"><span class="dot"></span>В сети</span><h1>Keenetic</h1>'+small('Версия '+esc(info.version))+'</div>',proxySwitch())+
 (info.proxy_mode==='telegram_only'?small('Только Telegram. Остальные сервисы подключаются напрямую.'):info.proxy_paused?small('Прокси выключен. Домашние устройства подключаются напрямую.'):'')+row('go:bot','bot','Telegram-бот',display(info.proxy),botState())+'</div><div class="stats">'+
 btn('go:health','<span class="metrichead">Процессор'+ico('cpu',17)+'</span><strong>'+(h.cpu_percent??'—')+' %</strong>'+bar(h.cpu_percent||0),'card metric')+
 btn('go:health','<span class="metrichead">Память'+ico('box',17)+'</span><strong>'+mb(h.used_kb)+' <span class="unit">/ '+mb(h.total_kb)+' МБ</span></strong>'+bar(n,n>85?'warn':''),'card metric')+'</div>'+
 memoryNotice(h)+
 sec('Карта сервисов',tx('go:routes','Все сервисы '+ico('arr',14)))+(info.routes?.length?card(join(info.routes.map(routeRow))):p('Данные о сервисах пока недоступны.'))+
 sec('Быстрый доступ')+card(row('fast','key',advanced()?'Пул ключей':'Подключения',display(info.proxy))+row('go:commands','system','Сервисные команды','Обновление, откат и перезапуск'))+
 sec('Накопитель')+card(row('go:health','box','Свободно '+mb(h.flash_free_kb)+' МБ','Всего '+mb(h.flash_total_kb)+' МБ'))
}
function health(){const h=data;return title('Ресурсы роутера',h.stale?'Последние доступные данные':h.age!=null?'Обновлено '+h.age+' с назад':'Состояние системы',ib('reload','sync','Обновить'))+
 memoryNotice(h,true)+pad(pair('<h2>Загрузка CPU</h2>',chip((h.cpu_percent??'—')+' %'))+gap+bar(h.cpu_percent||0))+
 card(row('','box','ОЗУ','Доступно '+mb(h.available_kb)+' из '+mb(h.total_kb)+' МБ')+row('','bot','Бот · RSS','Память процесса',mb(h.bot_rss_kb)+' МБ')+row('','shield','Xray · RSS','Память процесса',h.xray_rss_kb==null?'Нет замера':mb(h.xray_rss_kb)+' МБ')+
 (h.persistent_rss_kb!=null?row('','box','Постоянные процессы','Сумма RSS, включая бота',mb(h.persistent_rss_kb)+' МБ')+row('','clock','Временные процессы','Фоновые проверки и задачи',mb(h.temporary_rss_kb)+' МБ'):'')+row('','folder','Накопитель','Свободно '+mb(h.flash_free_kb)+' из '+mb(h.flash_total_kb)+' МБ',mb(h.flash_used_kb)+' МБ занято'))+sec('Службы')+card(row('go:bot','tg','Telegram-бот',botState()+' · '+display(info.proxy),'Настроить')+row('go:commands','globe','DNS и обслуживание','DNS Override '+(data.dns?'включён':'выключен'),'Настроить')+row('go:calls','signal','Звонки','Автообучение '+(data.learning?'включено':'неактивно'),'Настроить')+row('go:mode','settings','Режим программы',modes[modeKeys.indexOf(info.mode)],'Изменить'))}
function more(){
 return title('Ещё')+sec('Настройки')+card(
  row('go:theme','paint','Оформление',themes[theme.mode]+' · свой фон и оттенки текста','','purple')+
  row('go:mode','settings','Режим программы',modes[modeKeys.indexOf(info.mode)])+
  row('go:bot','tg','Telegram-бот','Прокси и замена ключа · '+display(info.proxy),'','blue')+
  (advanced()?row('go:checks','globe','Проверки ключей','Базовые и дополнительные сервисы'):'')+
  row('go:access','lock','Доступ к Mini App','Привязка и сеансы')+
  row('go:calls','signal','Звонки Telegram','Автообучение маршрутам звонков'))+
  sec('Инструменты')+card(row('go:diag','pulse','Диагностика маршрутов')+
  row('go:health','cpu','Состояние роутера'))+
  p('Bypass Keenetic · '+esc(info.version))
}
function bot(){return title('Telegram-бот')+card(row('','bot','Состояние',botState()))+gap+primary('start','Повторить запуск','play')+sec('Маршрут')+card(row('proxy','route','Прокси бота',display(info.proxy))+row('fast','key','Замена ключа'))+(info.recovery?note('Восстановление связи',info.recovery):'')+note('Локальная панель на Android','При ERR_LOCAL_NETWORK_PERMISSION_MISSING подключитесь к домашнему Wi-Fi. В разрешениях Chrome проверьте доступ к локальной сети или устройствам поблизости. Затем снова откройте панель.')+note('Если нет связи','Откройте домашнюю панель. Бот и Mini App не нужны для локального управления.')}
function mode(){return title('Режим программы')+card(join(modes.map((n,i)=>row('mode:'+i,info.mode===modeKeys[i]?'check':'settings',n,['Без пула, подписок и своих проверок','Все возможности пула','Отключит бота и Mini App'][i]))))}
// Only fixed, data-free events go to the Telegram mobile client.
function shortcut(){
 const native=window.TelegramWebviewProxy,app=window.Telegram?.WebApp;
 try{
  if(app?.addToHomeScreen)app.addToHomeScreen();
  else if(typeof native?.postEvent==='function'){
   const tg=window.Telegram??={};
   tg.WebView??={};
   tg.WebView.receiveEvent??=((name)=>{
    if(name==='home_screen_added')toast('Ярлык добавлен');
    if(name==='home_screen_failed')toast('Telegram не поддерживает ярлык на этом устройстве');
   });
   native.postEvent('web_app_add_to_home_screen','null')
  }else throw new Error();
  if(!$('#notice').textContent)toast('Подтвердите добавление в Telegram. Если окна нет, проверьте меню ⋮.')
 }catch{
  sheet('Ярлык недоступен',p('Откройте Mini App в мобильном Telegram. Проверьте пункт «На главный экран» в меню приложения и версию Telegram.')+act('close','Закрыть'))
 }
}
function access(){return title('Доступ к Mini App')+card(row('','lock','Владелец подтверждён',data.write?'Изменения разрешены':'Только просмотр')+row('','system','Открытые сеансы','Включая этот',data.count))+gap+card(row('shortcut','home','На главный экран','Ярлык Mini App на этом телефоне'))+gap+act('revoke','Закрыть другие сеансы')+act('logout','Выйти')+note('Привязка и отключение','В домашней панели откройте Mini App. Там можно отозвать сеансы, изменить права, сменить владельца или отключить надстройку.')}
const warnings=['Службы прокси и DNS перезапустятся. Возможен краткий перерыв связи.','Будет установлена версия программы с GitHub. Проверьте совместимость с Mini App, резервную копию и свободное место.','Из последней резервной копии будут восстановлены программа, ключи, списки, настройки прокси и режим работы.','Роутер сохранит настройки DNS и перезагрузится. Связь временно прервётся.','Роутер выключит DNS Override, сохранит настройки и перезагрузится. Связь временно прервётся.','Связь с роутером пропадёт до окончания перезагрузки.'];
function commandRow(i){
 const danger=[4,5].includes(i);
 if((i===3&&data.dns)||(i===4&&!data.dns))return row('','check',cmdLabels[i],'Текущий режим');
 return row('cmd:'+i,['sync','upload','clock','globe','globe','system'][i],cmdLabels[i],['Прокси и DNS','До последнего релиза','Из резервной копии','С перезагрузкой','С перезагрузкой','Связь временно прервётся'][i],'',danger?'danger':'')
}
function service(){return title('Сервисные команды','Версия '+esc(info.version))+
 card(commandRow(0)+commandRow(1)+commandRow(2))+
 sec('DNS Override',chip(data.dns?'Включён':'Выключен'))+card(commandRow(3)+commandRow(4))+
 sec('Роутер')+card(commandRow(5)+row('remove','trash','Удалить компоненты','Потребуется ввести слово подтверждения','','danger'))+
 note('Подтверждение','Проверьте выбранную команду и подтвердите её здесь. Перед обновлением или откатом убедитесь, что есть резервная копия.')}
function protocolGrid(a,k,f){return '<div class="proto">'+join(pro.map((t,i)=>btn(a+':'+i,'<span>'+t+'</span><span>'+f(i)+'</span>','choose','aria-pressed="'+(k===i)+'"')))+'</div>'}

function nameOf(o){return o.name||'Ключ № '+o.index}
// Pool probes describe the key, independently of this service's current route.
// Match the two base columns and state filters in the web pool table.
function matchesPoolFilter(o){
 const states=[o.tg||'unknown',o.yt||'unknown'];
 if(filter===1)return states.some(v=>v==='ok'||v==='warn');
 if(filter===2)return states.includes('fail');
 if(filter===3)return states.every(v=>v==='unknown');
 return true
}
function results(o){
 return [
 {base:true,icon:'telegram',label:'Telegram',state:o.tg||'unknown',ts:o.tg_ts,value:o.ms!=null?o.ms+' мс':''},
 {base:true,icon:'youtube',label:'YouTube',state:o.yt||'unknown',ts:o.evidence?.[3],value:o.mb!=null?o.mb+' Мбит/с':''},
 ...(o.extra||[]).map((state,i)=>({...data.checks?.[i],state}))];
}
function keyRow(o){
 if(!o)return '';
 const badges=join(results(o).filter(v=>v.base||v.state==='ok').map(v=>{
  const label=esc(v.label+' · '+serviceName[v.state]);
  const mark={fail:'×',warn:'!',unknown:'?'}[v.state];
  return '<span class="probe" role="img" aria-label="'+label+'" title="'+label+'">'+serviceIcon(v)+
   (mark?'<span class="probeMark '+esc(v.state)+'" aria-hidden="true">'+mark+'</span>':'')+'</span>'
 }));
 const mark=o.active?chip('Активен','pos'):'<span class="chooseKey">'+(info.write?'Выбрать':'Открыть')+ico('arr',15)+'</span>';
 return btn('detail:'+o.id,'<span class="keyTitle"><b>'+esc(nameOf(o))+'</b>'+mark+'</span>'+
 small((o.name?'№ '+o.index+' · ':'')+(o.ts?'Проверен '+stamp(o.ts):'Ещё не проверен'))+
 '<span class="keyChecks">'+badges+'</span>','line keyItem')
}
function keys(){
 const a=advanced(),t=pro[selection],g=protocolGrid('proto',selection,i=>data.counts?.[i]??(info.active?.[protocols[i]]?'✓':'—'));
 let part='';
 if(!a||tab===0){
  part=(data.current?card(keyRow(data.current)):note(info.active?.[proto()]?'Ключ установлен':'Нет активного ключа'))+gap+
   (a?primary('tab:1','Выбрать ключ из пула','list'):act('local','Установить ключ','key'))+(a?gap+card(row('local','key','Ввести новый ключ','Применить к '+t)+
   row('import','upload','Импорт ключей и подписок')+row('go:checks','globe','Дополнительные проверки')):'')
 }else if(tab===2){
  part=sec('Подписки',tx('import','Добавить'))+(join(data.rows.map((o,i)=>pad(pair('<b>'+esc(o.name||'Источник № '+(offset+i+1))+'</b>',chip(o.hwid?'С HWID':'Без HWID'))+
   p('Ключей · '+o.count+' · '+stamp(o.last)+(o.error?' · Ошибка обновления':''))+two(act('renew:'+i,'Обновить','sync'),act('unsubscribe:'+i,'Убрать','trash')))))||note('Нет подписок','Нажмите «Добавить», чтобы подключить источник по HTTPS.'))+pager()
 }else{
  const rows=data.rows.filter(matchesPoolFilter);
  part=(data.current?card(keyRow(data.current)):p('Активный ключ не выбран.'))+field('Найти ключ',input('query',search,64,'type="search" placeholder="Название или номер"'))+
   '<div class="filter">'+field('Показать',sel('filter',['Все','Работают','Проблемные','Не проверены'],filter))+
   field('Порядок',sel('sort',['Исходный','Telegram','YouTube','Качество YouTube','Свежесть'],sort))+'</div>'+
   sec('Другие ключи',small('Найдено · '+rows.length))+(rows.length?card(join(rows.map(keyRow))):note('Других записей нет'))+
   gap+two(act('import','Добавить','plus'),act('clear','Очистить','trash','risk'))+sec('Проверка')+
   card(row('go:checks','globe','Сервисы для проверки')+row('probe','play','Проверить '+t)+row('all','sync','Проверить все ключи'))
 }
 return title('Ключи',t,ib('local','plus','Добавить ключ'))+g+
  (data.assigned_count?note('Назначены адреса','В списке '+data.assigned_count+'. Проверки сервисов не назначены.'):'')+(a?seg('tab',['Подключение','Пул','Подписки'],tab):gap)+part
}
const serviceName={ok:'Работает',warn:'Нестабильно',fail:'Нет ответа',unknown:'Нет данных'};
function probeNote(o){
 const [source,both,last,,pool,tg,yt,oldTg,oldYt,timeout]=o.evidence||[];
 const kind={screening:'Проверка пула',live_polling:'Опрос Telegram',runtime:'Проверка маршрута',runtime_confirm:'Подтверждение маршрута'};
 const lines=[o.polling&&'Сейчас работает опрос Telegram',kind[source],both&&'Оба сервиса '+stamp(both),
  pool&&pool!==both&&'Пул '+stamp(pool),last&&'Последний успех '+stamp(last),
  timeout&&'Истекло время проверки',oldTg&&'Telegram — прошлый результат',oldYt&&'YouTube — прошлый результат',
  tg&&!timeout&&'Telegram — '+tg,yt&&!timeout&&'YouTube — '+yt].filter(Boolean);
 return lines.length?small(esc(lines.join(' · '))):''
}
function showKey(id){
 const o=[data.current,...data.rows].find(r=>r?.id===id);
 if(!o)return;
 sheet(esc(nameOf(o)),pair(chip(pro[selection]),small('№ '+o.index+' · '+stamp(o.ts)))+probeNote(o)+sec('Доступность')+
  card(join(results(o).map(v=>row('',serviceIcon(v),esc(v.label),serviceName[v.state]+(v.ts&&v.ts!==o.ts?' · '+stamp(v.ts):''),v.value||'')))+
  (o.score!=null?row('','pulse','Качество YouTube','Оценка из 100',o.score):''))+
 gap+(o.active?note('Используется сейчас','Для замены выберите другой ключ из списка.'):!info.write?note('Только просмотр',labels.readonly):primary('apply:'+o.id,'Применить ключ','check')+act('delete:'+o.id,'Удалить ключ','trash','risk')))
}
function pager(){return data.total>25||offset?pair(offset?tx('prev','← Назад'):'',small('Всего · '+data.total),offset+25<data.total?tx('next','Далее →'):''):''}
function checks(){return title('Проверки','Правила для пула ключей')+card(row('',serviceIcon({icon:'telegram'}),'Telegram')+row('',serviceIcon({icon:'youtube'}),'YouTube'))+sec('Дополнительные',tx('checkAdd','Добавить'))+
 (data.rows.length?card(join(data.rows.map((v,i)=>row('checkDelete:'+i,serviceIcon(v),esc(v.label),'','Убрать','danger')))):p('Нет дополнительных проверок.'))+
 pager()+gap+act('checksList','Добавить адреса в '+pro[selection],'route')}
function conflictBadge(){
 const known=(data.files??0)+(data.runtime??0);
 if(data.conflicts==null)return known?'≥ '+known:'Нет данных';
 return data.truncated?'≥ '+known:String(known)
}
function lists(){return title('Списки')+card((advanced()?row('go:routes','route','Карта сервисов','Назначения и готовые профили')+
 row('go:cross','swap','Пересечения адресов','Файлы и активные IP',chip(conflictBadge())):'')+row('go:move','folder','Перенос списка','С очисткой источника'))+sec('Редактор')+
 card(join(pro.map((s,i)=>row('edit:'+i,'list',s,files[i]))))+gap+act('go:diag','Диагностика маршрутов','pulse')}
function routes(){return title('Карта сервисов','Назначения по спискам адресов. Откройте сервис, чтобы увидеть все совпадения.',ib('reload','sync','Обновить'))+(advanced()&&info.write?primary('profile','Выбрать профиль','swap')+gap:'')+card(join(data.items.map(routeRow)))}
function editor(){
 const many=data.pages>1;
 sticky.innerHTML=act('back','Назад')+(info.write?primary('save','Сохранить','check'):'');
 return title(pro[file],currFile(),ib('reload','sync','Загрузить заново'))+
  (many?pair(data.page?tx('listPrev','← Назад'):'',small('Страница '+(data.page+1)+' из '+data.pages)+(data.page+1<data.pages?tx('listNext','Далее →'):'')):'')+
  field('Адресов на странице · '+data.count,'<textarea id="editor" rows="11" maxlength="32768" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="По одному домену или IP в строке">'+esc(data.content)+'</textarea>')+
  p('По одному домену, IP или подсети в строке. До 32 КиБ на страницу.')+
  (data.hidden?p('Скрыто строк с комментариями или служебными данными · '+data.hidden+'. Они сохранятся при редактировании.'):'')+
  two(act('addSet','Добавить набор','plus'),act('dropSet','Убрать набор','trash','risk'))
}
function move(){return title('Перенести список')+field('Откуда',sel('from',pro))+field('Куда',sel('to',pro,1))+note('Источник будет очищен','Адреса объединятся с выбранным списком.')+primary('move','Проверить перенос')}
const trafficName=o=>({tcp:'TCP',udp:'UDP',ipv6:'IPv6'}[o.traffic]||'IP');
const routeNames=o=>o.routes.map(display).join(' и ')||'Наборы IP';
function overlapRows(){
 return join((data.overlaps||[]).map((o,i)=>row('ipGroup:'+i,'swap',routeNames(o),trafficName(o)+' · Совпадений адресов',o.matches??'—')))
}
function overlapFiles(shared){
 const entries=shared?data.shared_rows:data.file_rows;
 const text=shared?'Эти записи разрешены в нескольких списках. Переносить их не требуется.':'Откройте нужный список, чтобы проверить или исправить запись.';
 sheet(shared?'Общие записи':'Конфликты в файлах',
  (entries?.length?p(text)+join(entries.map(o=>sec(o.names.map(esc).join(' · ')||'Запись списка')+card(join(o.routes.map(r=>row('edit:'+protocols.indexOf(r),'list',display(r),'Открыть список')))))):
  p(shared?'Разрешённых общих записей нет.':'В файлах конфликтов нет. Активные IP проверяются отдельно.'))+
  gap+act('go:lists','Все списки','list')+act('close','Закрыть'))
}
function ipGroup(i){
 const o=data.overlaps[i],samples=o.samples||[];
 const rows=join(samples.map((v,j)=>row(v.id?'ipChoice:'+i+':'+j:'','signal',esc(v.address),v.id?'Выбрать маршрут':'Пересечение подсетей · только просмотр')));
 sheet(trafficName(o)+' · '+routeNames(o),
  p('Показано '+samples.length+' из '+o.matches+'. Для подсетей доступна только проверка.')+
  (rows?card(rows):'')+gap+act('go:routes','Карта сервисов','route')+act('close','Закрыть'))
}
function ipChoice(i,j){
 const o=data.overlaps[i],m=o.samples[j];
 sheet(trafficName(o)+' · '+esc(m.address),
  p('Где оставить этот IP? Из второго активного набора он будет удалён. Списки останутся прежними. При обновлении DNS адрес может появиться снова.')+
  (info.write?gap+join(o.routes.map((r,n)=>act('keepIp:'+i+':'+j+':'+n,'Оставить в '+display(r),'route'))):p('Включён только просмотр.'))+
  act('close','Оставить как есть'))
}
function cross(){
 const limited=data.truncated?note('Показана часть результатов','Полный список можно открыть в редакторе адресов.'):'';
 const counts=card(row('overlapFiles','list','Конфликты в файлах','Адреса из разных списков',chip(data.files??'—'))+
  row('overlapLive','signal','Активные IP','Группы пересечений ipset',chip(data.runtime??'—'))+
  row('overlapShared','check','Общие записи','Разрешены в нескольких списках',chip(data.shared??'—')));
 const details=overlapRows();
 const live=data.runtime==null?note('Активные IP не проверены','Не удалось получить данные ipset. Повторите проверку позже.'):
  data.runtime?sec('Активные пересечения')+card(details)+p('Наборы IP меняются при работе роутера. Перенос строк в файлах не устраняет такие совпадения.'):'';
 const fix=data.files>0?sec('Конфликты в файлах')+p('Перенос затронет только конфликтующие записи файлов. Разрешённые общие записи исключены.')+
  (info.write?field('Оставить в',sel('keep',pro))+primary('resolve','Собрать в одном списке'):p('Включён только просмотр.')):'';
 const clean=data.files===0&&data.runtime===0?note('Конфликтов не найдено',data.shared?'Общие записи разрешены для этих сервисов.':''):'';
 return title('Пересечения адресов','Конфликты в файлах и активных наборах учитываются отдельно.')+counts+gap+act('reload','Проверить заново','sync')+limited+live+fix+clean
}
function diag(){return title('Диагностика',data.profiles.length+' из 8 профилей',ib('newDiag','plus','Создать профиль'))+
 (data.readonly?note('Не удалось прочитать профили.'):data.running?note('Идёт проверка маршрутов','Списки остаются прежними.',act('cancelDiag','Остановить','stop')):p('Сравнение доступности HTTPS по выбранным маршрутам.'))+
 join(data.profiles.map((o,i)=>pad(pair('<h2>'+esc(o.label||'Профиль № '+o.index)+'</h2>',chip(o.direct?'С прямым путём':'Только прокси'))+p(o.protocols.map(display).join(' · '))+
 (o.stale?p('Предыдущие измерения устарели.'):join(o.windows.map(w=>row('','signal',display(w.proto),w.ms!=null?'Медиана '+Math.round(w.ms)+' мс':'Нет данных',w.p95!=null?'p95 '+Math.round(w.p95)+' мс':''))))+
 two(primary('run:'+i,'Сравнить','play'),act('dropDiag:'+i,'Удалить','trash')))))+gap+act('newDiag','Создать профиль','plus')}
function newDiag(){
 if(data.readonly||data.profiles.length>=8||!data.wans.length)return toast('Проверьте доступность WAN и лимит профилей.');
 sheet('Новый профиль',field('Название',input('label'))+field('Публичный HTTPS-адрес',input('url','',512,'type="url"'))+
 field('Устройство',sel('device',['Роутер','Клиент локальной сети']))+'<div hidden id="client">'+field('Частный IPv4',input('ip','',15))+'</div>'+field('Подключение WAN',sel('wan',data.wans))+
 sec('От 1 до 3 прокси')+join(pro.map((v,i)=>check('p'+i,v,i===selection)))+check('direct','Сравнить с прямым путём')+
 p('При прямом соединении назначение будет видно провайдеру. Не используйте приватные ссылки.')+primary('saveDiag','Сохранить профиль'))
}
const eventMap={key_switch:'Смена ключа',web_command_start:'Запуск команды',web_command_finish:'Завершение команды',pool_apply:'Применение ключа',proxy_mode:'Смена режима',route_change:'Смена маршрута',subscription_refresh:'Подписка',update:'Обновление',rollback_update:'Откат',service_route:'Маршрут сервиса',service_profile:'Профиль',list_update:'Список',pool_probe:'Проверка',manual_install:'Установка ключа',event:'Системное событие'};
Object.assign(eventMap,{proxy_telegram:'Только Telegram',proxy_pause:'Прокси выключен',proxy_resume:'Прокси включён',key_switch_auto:'Автосмена ключа',service_route_apply:'Назначен маршрут',service_profile_apply:'Применён профиль',route_list_move:'Перенесён список',route_intersections_resolve:'Устранены пересечения',script_action_start:'Запущен сценарий',script_action_finish:'Сценарий завершён',call_learning_pause:'Обучение приостановлено',call_learning_resume:'Обучение возобновлено'});
const origins={mini:'Mini App',web:'Веб',telegram:'Telegram',auto:'Авто',system:'Система'};
function logRow(v){
 const name=eventMap[v.event]||eventMap.event;
 const action=v.command==='remove'?'Удалить компоненты':cmdLabels[commands.indexOf(v.command)];
 const auto=v.event==='key_switch_auto';
 const cause=auto&&(v.cause||(v.recovery?'Восстановление после сбоя':'Причина не сохранена'));
 const reason=auto?(v.apply_mode==='hot'?'Без перезапуска Xray':v.apply_mode==='restart'?'С перезапуском Xray':''):({ 'manual active key refresh':'Повторное применение','manual install':'Ручная установка','manual pool apply':'Выбор из пула'})[v.reason];
 const meta=[v.proto&&display(v.proto),origins[v.source],v.level==='error'?'Ошибка':['warning','warn'].includes(v.level)?'Предупреждение':''].filter(Boolean);
 const detail=[action,v.service,profiles[profileIds.indexOf(v.profile)],v.key,reason].filter(Boolean).join(' · ');
 return '<article class="event">'+pair('<b>'+name+'</b>',small(stamp(v.ts)))+
  (cause?'<div>'+esc(cause)+'</div>':'')+
  (detail?'<div>'+esc(detail)+'</div>':'')+small(meta.join(' · '))+'</article>'
}
function journal(){
 const type=['Все','Ключи','Маршруты','Остальные'],origin=['Все','Mini App','Веб','Telegram','Авто','Система'];
 const rows=data.events.filter(v=>{
  const k=/key|pool|install/.test(v.event)?1:/route|list|service/.test(v.event)?2:3;
  return (!logFilter||k===logFilter)&&(!logOrigin||['','mini','web','telegram','auto','system'][logOrigin]===v.source)
 });
 return title('Журнал','Последние 50 событий',ib('reload','sync','Обновить'))+card(row('go:health','cpu','Ресурсы роутера')+row('go:calls','signal','Обучение маршрутам звонков'))+
 '<div class="filter">'+field('Категория',sel('kind',type,logFilter))+field('Источник',sel('source',origin,logOrigin))+'</div>'+
 (rows.length?card(join(rows.map(logRow))):p('Нет событий по выбранным условиям.'))
}
function calls(){
 const available=advanced()&&data.enabled&&data.auto;
 return title('Звонки Telegram','Автоматическое обучение маршрутам Telegram',ib('reload','sync','Обновить'))+
  card(row('','signal','Автообучение',available?data.paused?'На паузе':data.watching?'Анализирует звонки':'Включено':'Отключено в настройках программы')+
   row('','route','Маршруты звонков',data.routes.map(display).join(', ')||'Нет свежих данных')+row('','search','Кандидатов','',String(data.candidates))+row('','check','Добавлено','',String(data.added)))+
  (available?gap+act('toggleCalls',data.paused?'Возобновить обучение':'Приостановить обучение',data.paused?'play':'pause')+p('Изменение сохранится после перезапуска. Уже добавленные адреса останутся без изменений.'):p('Требуются сложный режим и включённое автообучение в конфигурации программы.'))+
  (advanced()?sec('Сервисы')+card(row('go:routes','route','Карта сервисов','Настроить назначение Telegram')):'')
}
const pages={home,keys,lists,editor,log:journal,more,health,bot,commands:service,theme:themeUI,mode,access,calls,diag,cross,routes,checks,move};


let pending=null,routeSnapshot=null,summary=null,awaiting=false;
function inputKey(kind){
 const sub=kind==='enterSub',single=kind==='enterKey';
 const text=sub?'Подписка':single?'Установить ключ':'Импорт ключей';
 const fieldText=sub?'Ссылка HTTPS':single?'Новый ключ':'Ключи по одному в строке';
 const control=sub||single?input('entry','',sub?2048:8192,'type="password" autocapitalize="off" autocorrect="off"'):
   '<textarea rows="5" id="entry" maxlength="32768" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></textarea>';
 sheet(text+' · '+pro[selection],field(fieldText,control)+
  (sub?field('Название подписки',input('subName'))+check('hwid','Передавать HWID роутера источнику')+
   p('Передача идентификатора доступна только по вашему выбору. Используйте доверенный источник.'):p(single?'Будет заменён активный ключ.':'Ключи распределятся по протоколам. Для Vless используется выбранный пул.'))+
  p('Данные передаются роутеру по HTTPS и не сохраняются в настройках Mini App.')+
  primary(kind,'Проверить','check'))
}
function confirmationSheet(){
 const remove=summary.remove;
 sheet('Подтверждение','<h3>'+summary.title+'</h3>'+p(summary.detail)+
  (remove?field('Для удаления введите УДАЛИТЬ',input('confirmWord','',10)):'')+
  p('Подтверждение действует 90 секунд. Запрос можно отменить.')+
  act('execute',remove?'Удалить компоненты':'Подтвердить','check',summary.risk?'risk':'primary')+act('close','Отменить'))
}
function dismiss(){
 if(working)return;
 confirmAction=null;pending=null;approval='';
 if(awaiting&&!working&&actionId){
  const id=actionId;actionId='';awaiting=false;pending=null;
  api('dismiss',{id}).catch(()=>{})
 }
 close()
}
function propose(op,args,titleText,detail,revision=data.revision){
 if(!info.write||stale||working||!revision)return sheet('Действие недоступно',p(stale||!revision?labels.changed:working?labels.busy:labels.readonly)+act('close','Закрыть'));
 pending={op,args,revision};
 const risk=(op==='proxy_pause'&&args.paused==='1')||['pool_delete','pool_clear','pool_subscription_remove','custom_check_delete','remove_socialnet','route_diagnostics/remove','route_list_move','route_intersections_keep','set_app_mode'].includes(op)||op==='command'&&['reboot','dns_off','remove'].includes(args.command)||op==='install'||op==='save_unblock_list'&&!args.content.trim();
 summary={op,title:esc(titleText),detail:esc(detail),risk,remove:op==='command'&&args.command==='remove',screen,epoch};
 ask(summary.title,summary.detail,'Продолжить',prepare,risk)
}
async function prepare(){
 if(working||!alive)return;
 working=true;
 try{
  const intent=await api('intents',pending);actionId=intent.id;
  approval=intent.confirmation||'';awaiting=true;confirmationSheet()
 }catch(e){if(alive)sheet('Действие не принято',p(message(e))+act('close','Закрыть'))}
 finally{working=false}
}
function outcome(v){
 if(!alive||v.id!==actionId)return;
 if(v.state==='running'){
  working=true;clearTimeout(watchTimer);watchTimer=setTimeout(inspect,summary.firstPoll?2600:350);summary.firstPoll=true;
  toast('Выполняется…');return
 }
 working=false;
 if(v.state==='confirm'){awaiting=true;confirmationSheet();return}
 approval=''; actionId='';pending=null;
 if(['accepted','done','partial'].includes(v.state)){
  const stay=summary.screen===screen&&summary.epoch===epoch&&['route_intersections_keep','custom_checks_to_list','start','save_unblock_list','append_socialnet','remove_socialnet','pool_import','install','service_route_apply','service_profile_apply','call_learning','custom_check_delete','custom_check_add','pool_delete','pool_clear','pool_subscription_remove','pool_subscription_refresh','route_diagnostics/save','route_diagnostics/remove','route_diagnostics/run','route_diagnostics/cancel'].includes(summary.op);
  if(stay&&['save_unblock_list','append_socialnet','remove_socialnet'].includes(summary.op))listPage=0;
  if(stay&&summary.op==='pool_import'){offset=0;search='';sort=filter=0;if(tab!==2)tab=1}
  if(stay){dirty=false;refresh(true,view.scrollTop)}else if(summary.screen===screen&&!dirty)go('home','root');
  toast(summary.op==='save_unblock_list'?'Список сохранён. Маршруты обновляются.':v.state==='done'?'Изменения применены':v.state==='accepted'?'Запрос принят. Проверьте состояние операции.':labels.partial)
 }else sheet('Проверьте результат',p(labels[v.state]||labels.unknown)+act('close','Закрыть'))
}
async function inspect(){
 if(!actionId||!alive||document.hidden)return;
 try{outcome(await api('operations/'+actionId))}
 catch(e){working=false;if(alive)sheet('Итог не подтверждён',p(message(e))+act('inspect','Уточнить без повторного запуска')+act('close','Закрыть'))}
}
async function execute(){
 if(working||!actionId)return;
 working=true;
 const word=$('#confirmWord')?.value.trim();
 if(summary.remove&&word!=='УДАЛИТЬ'){working=false;return error('Введите УДАЛИТЬ заглавными буквами.')}
 const entry=pending?.args?.key??pending?.args?.import_payload??pending?.args?.content;
 try{const state=await api('actions',{id:actionId,confirmation:approval,entry,word});awaiting=false;close();outcome(state)}
 catch(e){
  working=false;if(!alive)return;
  if(e.message==='network'){awaiting=false;close();return inspect()}
  error(message(e))
 }
}
async function click(a){
 const [k,x]=a.split(':'),i=Number(x),type=proto(),list_name=currFile(),j=selection;
 if(requiresWrite(k)&&!info.write)return sheet('Только просмотр',p(labels.readonly)+act('close','Закрыть'));
 switch(k){
 case 'go':if(x==='checks')offset=0;go(x);break;
 case 'nav':go(x,'root');break;
 case 'back':go('','back');break;
 case 'reload':discard(()=>{dirty=false;close();refresh(true)});break;
 case 'close':dismiss();break;
 case 'proxyAlt':{let f=proxyAlternative;proxyAlternative=null;close();await f?.();break}
 case 'yes':{let f=confirmAction;confirmAction=null;close();await f?.();break}
 case 'execute':return execute();
 case 'inspect':close();return inspect();
 case 'logout':case 'revoke':
  ask(k==='logout'?'Завершить сеанс?':'Завершить остальные сеансы?','Для повторного входа понадобится открыть бота.','Подтвердить',async()=>{
   await api(k,{});if(k==='logout'){forgetReload();try{localStorage.removeItem(themeKey)}catch{}paint(newTheme());lock(labels.session)}else refresh(true)
  });break;
 case 'mode':if(modeKeys[i]===info.mode)return toast('Этот режим уже включён');propose('set_app_mode',{app_mode:modeKeys[i]},modes[i],i===2?'После перезапуска доступ из Telegram и Mini App прекратится. Возврат через локальную панель.':'Изменение вызовет перезапуск программы.');break;
 case 'toggleProxy':{
  if(stale||!info.revision||working)return toast(labels.changed);
  const mode=info.proxy_mode, revision=info.revision;
  const choose=async paused=>{
   if(!info.write||stale||revision!==info.revision||working)return toast(labels.changed);
   const title=['Включить прокси','Выключить полностью','Оставить только Telegram'][paused];
   pending={op:'proxy_pause',args:{paused},revision};
   summary={op:pending.op,title,detail:['Вернуть сохранённые маршруты для всех устройств.','Домашние устройства пойдут напрямую. Telegram может стать недоступен.','Только адреса Telegram через прокси. Остальные подключения напрямую. Общие IP могут совпадать.'][paused],risk:paused==='1',screen,epoch};
   await prepare()
  };
  confirmAction=()=>choose(mode==='normal'?'1':'0');
  proxyAlternative=()=>choose(mode==='telegram_only'?'1':'2');
  sheet(mode==='normal'?'Выключить прокси?':mode==='off'?'Прокси выключен':'Только Telegram',
   p('Для всех устройств дома. Открытые соединения могут сохранить прежний маршрут. Сайты на общем IP с Telegram могут идти через тот же прокси. После полного отключения верните прокси через веб-панель или мобильную сеть.')+gap+
   act('yes',mode==='normal'?'Выключить полностью':'Включить прокси','',mode==='normal'?'risk':'primary')+
   act('proxyAlt',mode==='telegram_only'?'Выключить полностью':'Оставить только Telegram','',mode==='telegram_only'?'risk':'primary')+act('close','Отмена'))
 };break;
 case 'toggleCalls':propose('call_learning',{paused:data.paused?'0':'1'},data.paused?'Возобновить автообучение?':'Приостановить автообучение?',data.paused?'Роутер продолжит анализ активности звонков.':'Добавление новых адресов звонков приостановится. Текущие маршруты сохранятся.');break;
 case 'cmd':if((i===3&&data.dns)||(i===4&&!data.dns))return toast('Этот режим DNS уже установлен');propose('command',{command:commands[i]},cmdLabels[i],warnings[i]);break;
 case 'remove':propose('command',{command:'remove'},'Удалить компоненты?','Программа и её компоненты будут удалены. Настройки роутера могут измениться, доступ к управлению будет потерян. Сначала сохраните резервную копию.');break;
 case 'proxy':sheet('Прокси бота',card(join([...pro,'Без прокси'].map((t,n)=>row('proxySet:'+n,'route',t,n<6&& !info.active?.[protocols[n]]?'Ключ не установлен':'')))));break;
 case 'proxySet':if((protocols[i]||'none')===info.proxy)return error('Этот маршрут уже выбран');if(i<6&&!info.active?.[protocols[i]])return error('Сначала установите ключ для '+pro[i]);propose('set_proxy',{proxy_type:protocols[i]||'none'},'Маршрут бота',display(info.proxy)+' → '+(pro[i]||'Без прокси')+'. Возможен перерыв связи.');break;
 case 'start':propose('start',{},'Запустить бота?',display(info.proxy)+'. Опрос Telegram проверяется отдельно.');break;
 case 'fast':selection=Math.max(0,protocols.indexOf(info.proxy));tab=advanced()?1:0;offset=0;search='';go('keys');break;
 case 'proto':selection=i;offset=sort=filter=0;search='';refresh(true);break;
 case 'tab':tab=i;offset=0;refresh(true);break;
 case 'prev':case 'next':offset=Math.max(0,offset+(k==='prev'?-25:25));refresh(true);break;
 case 'detail':showKey(x);break;
 case 'apply':case 'delete':{
  const o=data.rows.find(v=>v.id===x);
  if(!o)return;
  propose(k==='apply'?'pool_apply':'pool_delete',{type,key_id:x},(k==='apply'?'Применить · ':'Удалить · ')+pro[j],nameOf(o)+(k==='apply'?'. Возможен разрыв связи.':'. Удаление из пула необратимо.'));break}
 case 'clear':propose('pool_clear',{type},'Очистить '+pro[j]+'?',data.counts[j]+' записей. Активный ключ будет сохранён.');break;
 case 'local':inputKey('enterKey');break;
 case 'import':if(tab===2)inputKey('enterSub');else sheet('Добавить в пул',card(row('inputKeys','key','Ключи','Один или несколько')+row('inputSub','sync','Подписка','По ссылке HTTPS')));break;
 case 'inputKeys':inputKey('enterPool');break;
 case 'inputSub':inputKey('enterSub');break;
 case 'enterKey':case 'enterPool':case 'enterSub':{
  const value=val('entry'),single=k==='enterKey',sub=k==='enterSub';
  if(!value||new TextEncoder().encode(value).length>32768)return error('Проверьте заполнение и размер поля.');
  if(sub&&!value.startsWith('https://'))return error('Для подписки нужна ссылка HTTPS.');
  const hwid=sub&&checked('hwid'),count=value.split(/\r?\n/).filter(line=>line.trim()).length;
  const req=single?{type,key:value}:{type,import_payload:value,subscription_name:sub?val('subName'):'',send_router_hwid:hwid?'1':'0'};
  const revision=(single?await api('overview'):tab===2?await api('pools?type='+type):data).revision;
  if(!$('#entry')||proto()!==type||val('entry')!==value)return;
  propose(single?'install':'pool_import',req,(single?'Заменить ключ':sub?'Добавить подписку':'Импортировать ключи')+' · '+pro[j],single?'Соединение может кратковременно прерваться.':sub?(hwid?'Источник получит HWID роутера.':'Без передачи HWID.'):'Строк к импорту · '+count+'. Новые ключи будут проверены.',revision);
  break}
 case 'renew':case 'unsubscribe':propose('pool_subscription_'+(k==='renew'?'refresh':'remove'),{type,subscription_id:data.rows[i].id},'Источник № '+(offset+i+1),k==='renew'?'Загрузить изменения источника?':'Отключить источник с сохранением ключей?');break;
 case 'resume':propose('pool_resume',{},'Продолжить проверку?','Будут проверены только оставшиеся ключи.',operation.revision);break;
 case 'all':case 'probe':{
  const all=k!=='probe', selected=all?'':type, source=all?await api('pools?type=vless'):data;
  propose('pool_probe',{type:selected},'Начать проверку?',(all?'Все ключи':pro[j])+'. Увеличится нагрузка на память и сеть.',source.revision);break}
 case 'stopProbe':{const o=await api('operations');if(o.checking)propose('pool_probe_cancel',{},'Остановить проверку?','Предыдущие результаты сохранятся.',o.revision);else refresh(true);break}
 case 'checkAdd':sheet('Новая проверка',field('Шаблон',sel('preset',['Свой адрес',...data.presets.map(c=>c.label)]))+'<div id="manual">'+field('Название',input('label'))+field('Публичный HTTPS-адрес',input('url','',512))+'</div>'+p('Только открытые адреса без параметров и данных входа.')+primary('checkSave','Добавить'));break;
 case 'checkSave':{const t=data.presets[+val('preset')-1];propose('custom_check_add',{preset:t?.id||'',url:t?'':val('url'),label:t?'':val('label')},'Добавить проверку?',t?.label||val('label'));break}
 case 'checkDelete':propose('custom_check_delete',{id:data.rows[i].id},'Удалить проверку «'+data.rows[i].label+'»?','Это повлияет на оценку пригодности ключей.');break;
 case 'checksList':propose('custom_checks_to_list',{type},'Добавить адреса проверок?',pro[j]);break;
 case 'edit':file=i;listPage=0;go('editor');break;
 case 'listPrev':case 'listNext':discard(()=>{dirty=false;listPage=data.page+(k==='listNext'?1:-1);refresh(true)});break;
 case 'save':{
  const content=$('#editor').value;
  if(new TextEncoder().encode(content).length>32768)return toast('На странице больше 32 КиБ');
  if(/[:][/][/]|[#@=?]/.test(content))return toast('Допустимы только адреса без ссылок и комментариев');
  const lines=s=>new Set(s.split('\n').map(l=>l.trim()).filter(Boolean)),before=lines(data.content),after=lines(content);
  if(!dirty)return toast('Изменений нет');
  const plus=[...after].filter(l=>!before.has(l)),minus=[...before].filter(l=>!after.has(l));
  propose('save_unblock_list',{list_name,content,page:String(data.page)},'Сохранить '+list_name+'?','Добавлено '+plus.length+' · '+plus.slice(0,4).join(', ')+'. Удалено '+minus.length+' · '+minus.slice(0,4).join(', '));break}
 case 'addSet':case 'dropSet':{
  if(dirty)return toast('Сначала сохраните черновик');
  const snapshot=await api('routes');if(screen!=='editor'||dirty)return;
  const rows=[...snapshot.items,{id:'all',label:'Все сервисы'}];
  sheet(k==='addSet'?'Добавить набор':'Убрать набор',card(join(rows.map(o=>row((k==='addSet'?'append:':'removeSet:')+o.id,o.id==='all'?'globe':serviceIcon(o),esc(o.label))))));break}
 case 'append':case 'removeSet':propose(k==='append'?'append_socialnet':'remove_socialnet',{list_name,service_key:x,page:String(data.page)},list_name,(k==='append'?'Добавить ':'Убрать ')+(x==='all'?'все наборы':x));break;
 case 'move':{let source_list=files[+val('from')],target_list=files[+val('to')];if(source_list===target_list)return toast('Выберите разные списки');propose('route_list_move',{source_list,target_list},'Перенести весь список?',source_list+' → '+target_list+'. Источник будет очищен.');break}
 case 'shortcut':shortcut();break;
 case 'overlapFiles':case 'overlapShared':overlapFiles(k==='overlapShared');break;
 case 'overlapLive':sheet('Активные IP',(data.runtime?card(overlapRows()):p(data.runtime==null?'Нет данных об активных IP.':'Совпадений нет.'))+gap+act('reload','Проверить заново','sync')+act('close','Закрыть'));break;
 case 'ipGroup':ipGroup(i);break;
 case 'ipChoice':ipChoice(i,+a.split(':')[2]);break;
 case 'keepIp':{
  const parts=a.split(':'),o=data.overlaps[i],m=o.samples[+parts[2]],n=+parts[3];
  propose('route_intersections_keep',{member_id:m.id,target_protocol:o.routes[n]},'Изменить маршрут одного IP?',trafficName(o)+' · '+m.address+' · Оставить в '+display(o.routes[n])+', удалить из '+display(o.routes[1-n])+'. Файлы не изменятся.');break
 }
 case 'resolve':propose('route_intersections_resolve',{target_route:files[+val('keep')]},'Разрешить пересечения?','Конфликты в файлах · '+data.files+' → '+pro[+val('keep')]);break;
 case 'route':{
  const current=epoch;
  const snapshot=screen==='home'?await api('routes'):data;
  if(!alive||current!==epoch||modal.open)return;
  const o=snapshot.items.find(v=>v.id===x);if(!o)return;
  const route=routeView(o),target=protocols.indexOf(route.target);
  routeSnapshot={...o,revision:snapshot.revision};
  const options=pro.map((t,n)=>t+(o.total?' · '+(o.matches[protocols[n]]||0)+' из '+o.total:'')+(route.shared.includes(protocols[n])?' (общие)':''));
  sheet(esc(o.label),p(esc(routeSummary(o)))+
   (advanced()&&info.write?field('Назначить маршрут',sel('target',['Выберите протокол',...options],target+1))+
    (o.preset?check('also','Добавить проверку сервиса'):'')+
    primary('assign:'+x,'Проверить изменения'):p(advanced()?labels.readonly:'Изменения доступны в сложном режиме.')));break}
 case 'assign':{
  const n=Number(val('target'))-1,o=routeSnapshot;
  if(!protocols[n]||o?.id!==x)return error('Выберите протокол назначения');
  const add=!!$('#also')?.checked;
  if(!add&&routeView(o).target===protocols[n]&&o.complete_protocols?.includes(protocols[n]))return error('Этот маршрут уже назначен.');
  propose('service_route_apply',{service_key:x,target_protocol:protocols[n],add_check:add?'1':'0'},'Сменить маршрут?',o.label+' → '+pro[n]+'. Сейчас '+routeSummary(o)+'. Адреса сервиса будут перенесены в выбранный список.'+(add?' Будет добавлена проверка.':''),o.revision);break}
 case 'profile':sheet('Готовые профили',card(join(profiles.map((s,n)=>row('preset:'+n,'route',s)))));break;
 case 'preset':propose('service_profile_apply',{profile_id:profileIds[i]},'Изменить все маршруты?',profiles[i]);break;
 case 'newDiag':newDiag();break;
 case 'saveDiag':{
  const ps=protocols.filter((_,n)=>checked('p'+n));
  if(!ps.length||ps.length>3||!val('label'))return error('Укажите название и от 1 до 3 прокси.');
  propose('route_diagnostics/save',{revision:data.revision,label:val('label'),url:val('url'),device:+val('device')?val('ip'):'router',wan:data.wans[+val('wan')],protocols:ps,direct_allowed:checked('direct')?'1':'0'},'Сохранить профиль?',ps.map(display).join(', '));break}
 case 'run':case 'dropDiag':propose('route_diagnostics/'+(k==='run'?'run':'remove'),{profile_id:data.profiles[i].id,revision:data.revision},k==='run'?'Сравнить маршруты?':'Удалить профиль?', 'Профиль № '+(i+1)+(data.profiles[i].direct?' · прямой путь включён':''));break;
 case 'cancelDiag':propose('route_diagnostics/cancel',{},'Прервать диагностику?','Рабочие маршруты не изменятся.');break;
case 'theme':themeDraft.mode=i;redrawTheme();break;
case 'color':chooseColor(x);break;
case 'resetRole':chooseColor(defaults[themeDraft.mode][role]);break;
case 'resetPalette':themeDraft.colors[themeDraft.mode]=copy(defaults[themeDraft.mode]);redrawTheme();break;
case 'resetTheme':themeDraft=newTheme();role=0;redrawTheme();break;
case 'resetSliders':themeDraft.shade=55;themeDraft.trans=0;redrawTheme();break;
case 'saveTheme':saveTheme();break;
case 'cancelTheme':dirty=false;go('','back');break;
case 'jumpInk':$('#inkSection').scrollIntoView({block:'start'});$('#role').focus({preventScroll:true});break;
case 'jumpBg':view.scrollTop=0;view.focus({preventScroll:true});break;
case 'photo':$('#photo').click();break;
case 'example':case 'removePhoto':photoVersion++;themeDraft.photo=k==='example'?'preset':'';themeDraft.remember=false;redrawTheme();break;
}}


let debounce;
document.addEventListener('click',e=>{
 const b=e.target.closest('button[data-a]');
 if(b)click(b.dataset.a).catch(e=>{if(alive)error(message(e))})
});
document.addEventListener('input',e=>{
 let {id,value}=e.target;
 switch(id){
 case 'query':
  search=value;offset=0;clearTimeout(debounce);reading?.abort();
  debounce=setTimeout(()=>{if(screen==='keys'&&tab===1)refresh(false)},600);break;
 case 'editor':dirty=value!==data.content;break;
 case 'shade':case 'trans':themeDraft[id]=+value;dirty=true;paint(themeDraft);break;
 case 'custom':chooseColor(value);break;
 case 'hex':dirty=true;chooseColor(value,false);break
 }});
document.addEventListener('change',e=>{
 const {id,value,files,checked}=e.target;
 switch(id){
 case 'sort':sort=+value;offset=0;refresh(true);break;
 case 'filter':filter=+value;render();break;
 case 'kind':logFilter=+value;render();break;
 case 'source':logOrigin=+value;render();break;
 case 'role':role=+value;redrawTheme(false);break;
 case 'photo':photo(files[0]);break;
 case 'remember':themeDraft.remember=checked;dirty=true;break;
 case 'preset':$('#manual').hidden=!!+value;break;
 case 'device':$('#client').hidden=!+value;break
 }});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!modal.open&&alive&&(trail.length||screen!=='home'))click('back')});
modal.addEventListener('cancel',e=>{e.preventDefault();dismiss()});
// A native dialog receives backdrop taps itself. Do not dismiss on inner
// padding, scroll gestures, or a drag which started inside the sheet.
function onBackdrop(e){
 if(!modal.open||e.target!==modal)return false;
 const r=modal.getBoundingClientRect();
 return e.clientX<r.left||e.clientX>=r.right||e.clientY<r.top||e.clientY>=r.bottom
}
let outsideStart=null;
modal.addEventListener('pointerdown',e=>{outsideStart=e.isPrimary&&e.button===0&&onBackdrop(e)?[e.clientX,e.clientY]:null});
modal.addEventListener('pointercancel',()=>{outsideStart=null});
modal.addEventListener('click',e=>{
 const start=outsideStart;outsideStart=null;
 if(start&&onBackdrop(e)&&Math.hypot(e.clientX-start[0],e.clientY-start[1])<12){
  e.stopPropagation();dismiss()
 }
});
document.addEventListener('visibilitychange',()=>{
 if(!alive)return;
 if(document.hidden){clearTimeout(refreshTimer);clearTimeout(watchTimer);reading?.abort();return}
 if(working&&actionId)inspect();else if(!modal.open&&!dirty)refresh(false);else schedule()
});
// The HttpOnly cookie remains the only session identifier. Keep the form
// nonce in this tab only. Never persist Telegram's signed launch payload.
const reloadKey='bk.mini.reload.v1';
function forgetReload(){
 try{sessionStorage.removeItem(reloadKey)}catch{}
}
function reloadState(){
 try{
  const row=JSON.parse(sessionStorage.getItem(reloadKey));
  if(row&&typeof row.csrf==='string'&&/^[A-Za-z0-9_-]{32}$/.test(row.csrf)&&/^[0-9a-f]{24}$/.test(row.preferences))return row
 }catch{}
 return null
}
async function launchFingerprint(raw){
 if(!raw)return '';
 try{
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw));
  return Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,'0')).join('')
 }catch{return ''}
}
window.addEventListener('pagehide',()=>{if(alive)lock(labels.session)});
async function launch(){
 const hash=new URLSearchParams(location.hash.slice(1));
 const initData=hash.get('tgWebAppData');
 const clean=!location.hash&&!location.search;
 history.replaceState(null,'','/');
 const saved=reloadState();
 const fingerprint=await launchFingerprint(initData);
 // Some Telegram clients navigate back to the original fragment on reload.
 // A different launch must always go through the normal owner check.
 const reload=clean&&performance.getEntriesByType?.('navigation')?.[0]?.type==='reload';
 const resume=saved&&!window.opener&&(reload||(fingerprint&&fingerprint===saved.fingerprint));
 try{
  let session,overview;
  if(resume){
   csrf=saved.csrf;
   // Check revocation, expiry and cookie binding before painting private UI.
   overview=await api('overview');
   session=saved
  }else{
   forgetReload();
   if(!initData)return lock(labels.launch);
   session=await api('session',{initData});
   if(!session.csrf)return lock(labels.session);
   csrf=session.csrf;
   try{sessionStorage.setItem(reloadKey,JSON.stringify({csrf,preferences:session.preferences,fingerprint}))}catch{}
  }
  alive=true;themeKey=storageKey+'.'+session.preferences;theme=loadTheme();paint(theme);
  await refresh(true,0,overview)
 }catch(e){lock(message(e))}
}
launch();
})();
