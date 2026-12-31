let boardSignature, shipmentSignature, lastShipment, activeTrip, tripVersion=0;
const facility=id=>data.hospitals.find(h=>h.id===id);
function button(text,action){
 const b=document.createElement('button');
 b.type='button';b.textContent=text;b.onclick=action;return b;
}
async function exchangeAction(control,path,body){
 control.disabled=true;
 try{
  await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  await refresh();el('peerMessage').textContent=path.includes('accept')?'Offer accepted. Shipment dispatched.':path.endsWith('offer')?'Offer sent.':'Request shared with hospitals.';
 }catch(error){el('peerMessage').textContent=error.message}
 finally{control.disabled=false}
}
function renderExchange(){
 const {needs,offers,shipments}=data.exchange,own=data.signed_in_hospital;
 el('peerNeed').hidden=!own;
 if(!el('peerGroup').options.length){
  options('peerGroup',data.groups.map(g=>[g,g]));
  el('peerNeed').onsubmit=e=>{e.preventDefault();exchangeAction(e.submitter,'/exchange/request',{blood_type:el('peerGroup').value,quantity:Number(el('peerQty').value)})};
 }
 const signature=JSON.stringify([needs,offers]);
 if(signature!==boardSignature){
  boardSignature=signature;
  const cards=needs.map(n=>{
   const card=document.createElement('article'),title=document.createElement('strong'),info=document.createElement('p');
   title.textContent=facility(n.hospital).name+' / '+n.blood_type;
   info.textContent=n.remaining+' of '+n.quantity+' units still needed';
   card.append(title,info);
   const relevant=offers.filter(o=>o.request_id===n.id);
   for(const o of relevant){
    const line=document.createElement('p');line.textContent=facility(o.supplier).name+' offered '+o.quantity+' unit(s). ';
    if(o.accepted)line.append(o.accepted+' dispatched.');
    else if(own===n.hospital&&n.remaining)line.append(button('Accept '+Math.min(n.remaining,o.quantity)+' unit(s)',e=>exchangeAction(e.currentTarget,'/exchange/accept/'+o.id,{})));
    card.append(line);
   }
   if(own&&own!==n.hospital&&n.remaining&&!relevant.some(o=>o.supplier===own&&o.accepted)){
    const form=document.createElement('form'),label=document.createElement('label'),units=document.createElement('input'),send=document.createElement('button');
    units.type='number';units.required=true;units.min=1;units.max=n.remaining;units.value=1;
    label.append('Units your hospital can supply',units);send.textContent='Send offer';
    form.append(label,send);form.onsubmit=e=>{e.preventDefault();exchangeAction(send,'/exchange/offer',{request_id:n.id,quantity:Number(units.value)})};
    card.append(form);
   }
   return card;
  });
  el('peerBoard').replaceChildren(...(cards.length?cards:['No hospital exchange requests yet.']));
 }
 const latest=shipments[0]?.id||0;
 if(shipmentSignature!==JSON.stringify(shipments)){
  shipmentSignature=JSON.stringify(shipments);
  el('shipments').replaceChildren(...shipments.slice(0,8).map(s=>button('Replay #'+s.id+' / '+s.blood_type+' to '+facility(s.destination).name,()=>playShipment(s))));
  if(latest && (lastShipment!==undefined && latest>lastShipment || lastShipment===undefined && Date.now()-Date.parse(shipments[0].created_at.replace(' ','T')+'Z')<60000))playShipment(shipments[0]);
 }
 lastShipment=latest;
}
async function playShipment(s){
 el('overview').hidden=false;
 const version=++tripVersion,from=facility(s.supplier),to=facility(s.destination);
 const start=from?[from.lat,from.lon]:data.bank,end=[to.lat,to.lon];
 const name=(from?from.name:'Central supply bank')+' to '+to.name+' / '+s.units+' '+s.blood_type+' unit(s)';
 const radians=Math.PI/180;
 const h=Math.sin((end[0]-start[0])*radians/2)**2+
  Math.cos(start[0]*radians)*Math.cos(end[0]*radians)*Math.sin((end[1]-start[1])*radians/2)**2;
 const km=12742*Math.asin(Math.sqrt(Math.min(1,h)));
 const departure=Date.parse(s.created_at.replace(' ','T')+'Z');
 activeTrip={points:[start,end],name,source:'Direct-line simulation',start:performance.now(),
  cargo:s.units+' '+s.blood_type+' red-cell unit'+(s.units===1?'':'s'),origin:from?from.name:'Central supply bank',
  destination:to.name,departure,seconds:Math.max(1,Math.round(km*1.4/25*3600)),etaSource:'Distance-based estimate'};
 map();
 try{
  const coords=[start,end].map(p=>p[1]+','+p[0]).join(';');
  const response=await fetch('https://router.project-osrm.org/route/v1/driving/'+coords+'?overview=full&geometries=geojson',{signal:AbortSignal.timeout(4500),credentials:'omit'});
  if(!response.ok)return;
  const route=(await response.json()).routes?.[0];
  if(version!==tripVersion||!route?.geometry?.coordinates?.length)return;
  activeTrip={...activeTrip,points:route.geometry.coordinates.map(([lon,lat])=>[lat,lon]),source:'Road route / OSRM',
   seconds:route.duration>0?route.duration:activeTrip.seconds,etaSource:route.duration>0?'OSRM driving estimate':activeTrip.etaSource};
  map();
 }catch{/* The direct route remains visible when road routing is unavailable. */}
}
function drawShipment(box,z,left,top){
 if(!activeTrip)return;
 const t=activeTrip,points=t.points.map(p=>{const xy=project(...p,z);return [xy[0]-left,xy[1]-top]});
 const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path'),vehicle=document.createElementNS(ns,'text');
 svg.classList.add('trip-overlay');
 path.setAttribute('d',points.map(([x,y],i)=>(i?'L':'M')+x+' '+y).join(' '));
 path.setAttribute('fill','none');path.setAttribute('stroke','#952e43');path.setAttribute('stroke-width','4');
 if(t.source.startsWith('Direct'))path.setAttribute('stroke-dasharray','7 5');
 vehicle.textContent=String.fromCodePoint(0x1f691);vehicle.setAttribute('font-size','27');vehicle.setAttribute('text-anchor','middle');
 svg.append(path,vehicle);box.append(svg);
 vehicle.classList.add('ambulance-marker');
 vehicle.setAttribute('tabindex','0');
 vehicle.setAttribute('role','button');
 vehicle.setAttribute('aria-label','Shipment details: '+t.cargo);
 const tip=document.createElement('div'),cargo=document.createElement('strong'),routeText=document.createElement('div'),clock=document.createElement('div');
 tip.className='ambulance-card';tip.id='shipment-details';tip.hidden=true;
 vehicle.setAttribute('aria-describedby',tip.id);
 cargo.textContent=t.cargo;
 routeText.textContent=t.origin+' to '+t.destination;
 tip.append(cargo,routeText,clock);box.append(tip);
 let pinned=false;
 function reveal(){tip.hidden=false}
 function dismiss(){if(!pinned)tip.hidden=true}
 vehicle.onpointerenter=reveal;vehicle.onpointerleave=dismiss;
 vehicle.onfocus=reveal;vehicle.onblur=()=>{pinned=false;dismiss()};
 vehicle.onclick=()=>{pinned=!pinned;tip.hidden=!pinned};
 vehicle.onkeydown=e=>{if(e.key==='Escape'){pinned=false;dismiss()}else if(e.key==='Enter'||e.key===' '){e.preventDefault();vehicle.onclick()}};
 const arrival=t.departure+t.seconds*1000;
 const arrivalTime=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit'}).format(arrival)+' IST';
 function updateEta(){
  if(!svg.isConnected||t!==activeTrip)return;
  const seconds=Math.max(0,Math.ceil((arrival-Date.now())/1000));
  const eta=seconds?'ETA '+arrivalTime+' ('+Math.floor(seconds/60)+'m '+String(seconds%60).padStart(2,'0')+'s remaining)':'Estimated arrival time passed ('+arrivalTime+')';
  clock.textContent=eta+' / '+t.etaSource;
  el('trip').textContent=t.name+' / '+t.source+' / '+eta;
  if(seconds)setTimeout(updateEta,1000);
 }
 updateEta();
 const length=path.getTotalLength(),duration=matchMedia('(prefers-reduced-motion: reduce)').matches?0:10000;
 function frame(){
  if(!svg.isConnected||t!==activeTrip)return;
  const progress=duration?Math.min(1,(performance.now()-t.start)/duration):1;
  const pos=path.getPointAtLength(length*progress);
  vehicle.setAttribute('x',pos.x);vehicle.setAttribute('y',pos.y+6);
  if(progress<1)requestAnimationFrame(frame);
 }
 frame();
}
