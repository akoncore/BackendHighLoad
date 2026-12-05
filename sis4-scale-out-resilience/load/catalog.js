import http from 'k6/http';
import { check } from 'k6';
const base=__ENV.BASE_URL || 'http://catalog:8080';
export const options={
 scenarios:{reads:{executor:'ramping-arrival-rate',startRate:50,timeUnit:'1s',preAllocatedVUs:50,maxVUs:300,
 stages:[{target:100,duration:'1m'},{target:500,duration:'2m'},{target:1000,duration:'2m'},{target:100,duration:'1m'}]}},
 thresholds:{http_req_failed:['rate<0.01'],http_req_duration:['p(95)<200','p(99)<500'],checks:['rate>0.99'],dropped_iterations:['count==0']}
};
export function setup(){
 const ids=[];
 for(let i=0;i<100;i++){
  const key='xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g,c=>{const r=Math.random()*16|0;return (c==='x'?r:(r&3|8)).toString(16);});
  const res=http.post(base+'/api/v1/products',JSON.stringify({title:'load-'+i,price:'100.00',stock:10,currency:'KZT',category_id:1}),
   {headers:{'Content-Type':'application/json','Idempotency-Key':key}});
  if(res.status!==201) throw new Error('seed failed: '+res.status);
  ids.push(res.json('id'));
 }
 return ids;
}
export default function(ids){
 const card=Math.random()<0.8;
 const id=ids[Math.floor(Math.random()*ids.length)];
 const res=http.get(base+'/api/v1/products'+(card?'/'+id:'?limit=20'),{tags:{name:card?'GET product':'GET list'}});
 check(res,{'HTTP 200':r=>r.status===200,'valid body':r=>r.status===200 && (card?r.json('id')===id:Array.isArray(r.json('items')))});
}
export function handleSummary(data){return {'/results/summary.json':JSON.stringify(data,null,2)};}
