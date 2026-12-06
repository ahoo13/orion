// Reproduce P001 from a locally acquired CSV. Node.js standard library only.
// Usage: node athena/p001.mjs /path/to/BTCUSDT_1h_Cleaned.csv
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
const raw=readFileSync(process.argv[2]);
const gitBlobSha=createHash('sha1').update('blob '+raw.length+'\0').update(raw).digest('hex');
const expected='629859ca96ea5e13816c10ce74bdd48e01ba93dd';
if(gitBlobSha!==expected)throw Error('Source blob mismatch: '+gitBlobSha);
const rows=raw.toString('utf8').trim().split(/\r?\n/);
if(rows[0]!=='Date,Open,High,Low,Close,Volume'||rows.length!==17545)throw Error('Schema or row count');
const a=rows.slice(1).map(l=>{const [d,...v]=l.split(',');const [day,mo,y,h,m]=d.match(/\d+/g).map(Number);return [Date.UTC(y,mo-1,day,h,m),...v.map(Number)]});
for(let i=0;i<a.length;i++){const [t,o,h,l,c,v]=a[i];if(a[i].length!==6||![t,o,h,l,c,v].every(Number.isFinite)||Math.min(o,h,l,c)<=0||h<Math.max(o,c,l)||l>Math.min(o,c,h)||v<0||(i&&t-a[i-1][0]!==3600000))throw Error('Invalid row or gap at '+i)}
const idx=a.findIndex(x=>x[0]>=Date.UTC(2025,0,1));
let wealth=1,peak=1,dd=0,n=0,w=0;
for(let t=idx;t<a.length-2;t++){if(a[t][4]<=a[t-1][4])continue;const ret=a[t+2][4]/a[t+1][4]-1-.002;wealth*=1+ret;peak=Math.max(peak,wealth);dd=Math.max(dd,1-wealth/peak);n++;if(ret>0)w++}
let bhPeak=1,bhDD=0;
for(let t=idx+1;t<a.length;t++){const x=a[t][4]/a[idx+1][4]-.002;bhPeak=Math.max(bhPeak,x);bhDD=Math.max(bhDD,1-x/bhPeak)}
console.log(JSON.stringify({gitBlobSha,rows:a.length,holdoutBars:a.length-idx,eligibleSignals:a.length-idx-2,trades:n,wins:w,winRate:w/n,return:wealth-1,maxDrawdown:dd,alwaysLongReturn:a.at(-1)[4]/a[idx+1][4]-1-.002,alwaysLongDrawdown:bhDD,flatReturn:0},null,2));
