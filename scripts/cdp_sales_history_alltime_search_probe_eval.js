(async () => {
 const assert=(v,m)=>{if(!v)throw new Error(m)};
 assert(location.origin==='http://127.0.0.1:5173','Local Docker only');
 const sleep=ms=>new Promise(r=>setTimeout(r,ms));
 const wait=async f=>{for(let i=0;i<150;i++){const v=f();if(v)return v;await sleep(100)}throw new Error('Timed out waiting for UI')};
 const set=async(e,value)=>{assert(e,'Input missing');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,value);e.dispatchEvent(new Event('input',{bubbles:true}));await sleep(100)};
 const originalFetch=window.fetch, originalOpen=window.open;
 const calls=[];let printed='';
 const search=()=>document.querySelector('input[placeholder*="Invoice ID/Medicine/Customer"]');
 const noDates=params=>!['date_from','date_to','time_from','time_to'].some(k=>params.has(k));
 const ordered=rows=>rows.every((row,i)=>!i||[rows[i-1].date,rows[i-1].time,String(rows[i-1].id).padStart(12,'0')].join('|')>=[row.date,row.time,String(row.id).padStart(12,'0')].join('|'));
 try {
  window.fetch=async(url,opts={})=>{
   const res=await originalFetch(url,opts), u=new URL(url,location.origin);
   if(['/api/sales','/api/reports/sales-summary'].includes(u.pathname)){
    const body=await res.clone().json();calls.push({path:u.pathname,params:u.searchParams,body,status:res.status});
   }
   return res;
  };
  await set(document.querySelector('input[placeholder="Mobile Number or Email"]'),'admin@hassanpharmacy.test.com');
  await set(document.querySelector('input[placeholder="Password"]'),'admin123');
  [...document.querySelectorAll('button')].find(e=>e.textContent.trim()==='Login').click();
  await wait(search);
  const get=async path=>{const r=await originalFetch(path,{headers:{Authorization:'Bearer '+localStorage.getItem('hassanPharmacyToken')}});assert(r.ok,'API request failed');return r.json()};
  const all=await get('/api/sales?paged=true&limit=5000');
  const source=all.items.find(s=>s.customer_name&&!['walk-in','walk in'].includes(s.customer_name.toLowerCase())&&s.items.length);
  assert(source,'No named sale available');
  await set(document.querySelector('.sales-history-report input[type="date"]'),'2000-01-01');
  const times=document.querySelectorAll('.sales-history-report input[type="tel"]');
  await set(times[0],'01:00 PM');await set(times[1],'02:00 PM');
  await wait(()=>calls.some(c=>c.params.get('date_from')==='2000-01-01'&&c.params.get('time_from')==='13:00:00'));
  const searchFor=async term=>{
   const start=calls.length;await set(search(),term);
   const page=await wait(()=>calls.slice(start).find(c=>c.path==='/api/sales'&&c.params.get('q')===term));
   const summary=await wait(()=>calls.slice(start).find(c=>c.path==='/api/reports/sales-summary'&&c.params.get('q')===term));
   assert(noDates(page.params)&&noDates(summary.params),'Search still includes date/time bounds');
   assert(page.status===200&&page.body.total>0,'Expected results missing');assert(ordered(page.body.items),'Results not newest first');
   await sleep(150);
   assert(document.querySelector('.report-search-note')?.textContent.includes('all dates'),'Scope note missing');
   assert([...document.querySelectorAll('.sales-report-date-controls input')].every(e=>e.disabled),'Date/time controls still active');
   return page;
  };
  const customer=await searchFor(source.customer_name);
  assert(customer.body.items.some(s=>s.id===source.id),'Customer result outside selected date missing');
  const medicine=await searchFor(source.items[0].product_name);
  assert(medicine.body.items.some(s=>s.id===source.id),'Medicine result outside selected date missing');
  await set(search(),'');await wait(()=>!document.querySelector('.sales-history-report input[type="date"]').disabled);
  document.querySelector('.report-tabs input[value="range"]').click();await sleep(100);
  const dates=document.querySelectorAll('.sales-history-report input[type="date"]');
  await set(dates[0],'2000-01-01');await set(dates[1],'2000-01-02');
  const broad=await searchFor('a');assert(broad.body.total>50,'Insufficient results for pagination check');
  const start=calls.length;
  [...document.querySelectorAll('.pagination button')].find(e=>e.textContent.includes('NEXT')).click();
  const page2=await wait(()=>calls.slice(start).find(c=>c.path==='/api/sales'&&c.params.get('skip')==='50'));
  assert(noDates(page2.params)&&ordered([...broad.body.items,...page2.body.items]),'Pagination lost scope or ordering');
  window.open=()=>({document:{write:html=>{printed=html},close(){}},focus(){},print(){}});
  document.querySelector('.report-print').click();await sleep(80);
  document.querySelector('input[name="print-option"][value="entire"]').click();await sleep(80);
  const printStart=calls.length;
  document.querySelector('.print-options-actions .primary').click();
  await wait(()=>printed);
  const printCall=calls.slice(printStart).find(c=>c.path==='/api/sales');
  assert(printCall&&noDates(printCall.params)&&printCall.params.get('skip')==='0','Entire print lost scope');
  assert(printed.includes('All dates')&&!printed.includes('01/01/2000 to'),'Incorrect printed date scope');
  const clearStart=calls.length;await set(search(),'   ');
  const cleared=await wait(()=>calls.slice(clearStart).find(c=>c.path==='/api/sales'&&!c.params.has('q')));
  assert(cleared.params.get('date_from')==='2000-01-01'&&cleared.params.get('date_to')==='2000-01-02','Date range not restored');
  assert(cleared.params.get('time_from')==='13:00:00'&&cleared.params.get('skip')==='0','Time/page not restored');
  await sleep(150);assert(!document.querySelector('.report-search-note'),'Search hint not cleared');
  return {passed:true,realDockerApi:true,readOnly:true,customerSearchAllDates:true,medicineSearchAllDates:true,summaryAllDates:true,paginationNewestFirst:true,printAllDates:true,dateAndTimeRestoredOnClear:true,customerMatches:customer.body.total,medicineMatches:medicine.body.total};
 }catch(e){return {passed:false,error:e.message,text:document.body.innerText,requests:calls.map(c=>({path:c.path,query:c.params.toString(),status:c.status}))}}
 finally{window.fetch=originalFetch;window.open=originalOpen;localStorage.removeItem('hassanPharmacyToken');localStorage.removeItem('hassanPharmacyUser')}
})()
