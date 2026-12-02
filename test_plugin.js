const fs=require('fs'), vm=require('vm'), assert=require('assert');
const src=fs.readFileSync(__dirname+'/new/universal-streambot.js','utf8');
let now=1000000,playing=false, track=null, chID='1', desc='', stopped=0, events={}, cmds={}, messages=[], intervals=[], globalStore={}, jobs={}, requests=[], prepared=[], logs=[];
const channel={id:()=>chID, chat:m=>messages.push(['channel',m]),setName:()=>{}};
const client={uid:()=> 'U1',isSelf:()=>false,getChannels:()=>[channel],chat:m=>messages.push(['private',m])};
const client2={...client,uid:()=> 'U2'};
const bot={uid:()=> 'BOT',moveTo:()=>{},setDescription:m=>{desc=m}};
const backend={getCurrentChannel:()=>channel,getBotClient:()=>bot,getChannelByID:()=>channel,getNick:()=> 'Bot',getClientByNick:()=>null};
const engine={log:m=>logs.push(m),getCommandPrefix:()=> '!',setNick:()=>{}};
let failStarts=0, suppressTrack=false, attempts=0, initialReady=true, deferTimers=false, timers=[];
const media={playURL:u=>{assert(!u.includes('REDACTED_SECRET'));track={url:()=>u,sourceURL:()=>u,title:()=>u,type:()=> 'url',tempTitle:()=>'',tempArtist:()=>'',album:()=>'',id:()=>''};attempts++; if(failStarts>0){failStarts--;playing=false;return true} playing=true;if(!suppressTrack)fire('track',track);return true},stop:()=>{stopped++;playing=false;if(track)fire('trackEnd',track);return true},getCurrentTrack:()=>track,getQueue:()=>[],getActivePlaylist:()=>null,clearPlaylist:()=>{throw new Error('native clear on streambot play')}};
let volume=50; const audio={isPlaying:()=>playing,getVolume:()=>volume,setVolume:v=>{volume=v;return true},getTrackPosition:()=>1000};
const store={setGlobal:(k,v)=>{globalStore[k]=v},getGlobal:k=>globalStore[k]};
const event={on:(n,f)=>{(events[n] ||= []).push(f)}};
function fire(n,arg){for(const f of events[n]||[]) f(arg)}
const command={createCommand:n=>{const c={name:n,help(){return this},alias(...a){for(const x of a)cmds[x]=this;return this},checkPermission(f){this.perm=f;return this},addArgument(){return this},exec(f){this.fn=f;return this}};cmds[n]=c;return c}};
const http={simpleRequest:(opts, cb)=>{const u=new URL(opts.url), id=u.searchParams.get('id');requests.push(u.pathname);let data={};if(u.pathname.endsWith('/prepare')){let input=u.searchParams.get('input');prepared.push(input);jobs[id]={ticket:'a'.repeat(48),state:'working',ready:initialReady,bytes:1600000,meta:{title:'Real title '+input,artist:'Real artist',duration:100,source:'Youtube'}};data={ticket:jobs[id].ticket}}else if(u.pathname.endsWith('/status')){data=jobs[id]||{state:'missing'}}else if(u.pathname.endsWith('/cancel')){delete jobs[id];data={ok:true}}cb(null,{statusCode:200,data:JSON.stringify(data)})}};
const modules={event,engine,media,audio,http,backend,store,command};
function load(code,config){vm.runInNewContext(code,{require:n=>modules[n],registerPlugin:(_,fn)=>fn({},config),Date:{now:()=>now},setInterval:f=>intervals.push(f),setTimeout:f=>{if(deferTimers)timers.push(f);else f()},console,encodeURIComponent,decodeURIComponent});}
function run(n,arg='',c=client,mode=2){now+=3000;const ev={mode,client:c,channel,text:'!'+n+' '+arg};const cmd=cmds[n];assert(cmd);assert(!cmd.perm||cmd.perm(c));cmd.fn(c,{url:arg},m=>messages.push([mode===2?'channel':'private',m]),ev)}
load(src,{adminUID:''});fire('load');assert(cmds.p===cmds.play&&cmds.q===cmds.queue&&cmds.s===cmds.skip);
run('p','نام آهنگ',client2);assert.equal(prepared[0],'autosearch:نام آهنگ');assert(playing);const first=track.url();
run('play','https://soundcloud.com/miles-dll/late-night-disco');assert.equal(track.url(),first);assert.equal(prepared.length,1);
intervals[0]();assert(globalStore['universal-streambot:display:BOT'].title.startsWith('Real title'));
run('pause');assert(!playing);assert.equal(prepared.length,1);run('resume');assert(playing);assert(track.url().includes('resume=1'));assert.equal(prepared.length,1);
const id=new URL(track.url()).searchParams.get('id');jobs[id].error='unavailable';jobs[id].state='failed';intervals[0]();assert.equal(prepared.length,2);assert(playing);assert(messages.some(x=>x[1].includes('Media unavailable')));
run('stop');assert(!playing);run('q');assert(messages.at(-1)[1].includes('empty'));assert(messages.some(x=>x[0]==='channel'));
console.log('PASS: mock command aliases, blank UID, Unicode search, non-interruption, pause/resume, error skip, stop');

// A missing track event with real matching playback must not cause a retry.
suppressTrack=true;run('p','missing event');let id2=new URL(track.url()).searchParams.get('id');let before=attempts;
now+=120000;intervals[0]();assert(playing);assert.equal(attempts,before);assert(logs.some(x=>x.includes('Track started (player state) '+id2)));run('stop');suppressTrack=false;
// Initial proxy disconnect: wait for completed cache, retry once with a new generation.
failStarts=1;run('p','retry fixture');let failedId=new URL(track.url()).searchParams.get('id');let preparedCount=prepared.length;before=attempts;
run('p','next fixture');assert.equal(prepared.length,preparedCount);
jobs[failedId].state='done';now+=11000;intervals[0]();assert(playing);assert.equal(attempts,before+1);assert.equal(prepared.length,preparedCount);assert(track.url().includes('g=1'));run('stop');
// Two unsuccessful starts: no third attempt; advance to the next queued request.
failStarts=2;run('p','twice failed');failedId=new URL(track.url()).searchParams.get('id');run('p','next valid');jobs[failedId].state='done';before=attempts;now+=11000;intervals[0]();assert.equal(attempts,before+1);assert(!playing);now+=21000;intervals[0]();assert(playing);assert.equal(attempts,before+2);assert.notEqual(new URL(track.url()).searchParams.get('id'),failedId);run('stop');
// No playURL until engine says ready, including stop while awaiting readiness.
initialReady=false;deferTimers=true;before=attempts;run('p','waiting buffer');assert.equal(attempts,before);let waitingId=Object.keys(jobs)[0];assert(waitingId);jobs[waitingId].ready=true;timers.shift()();assert.equal(attempts,before+1);run('stop');
run('p','stop during buffer');assert(!playing);run('stop');for(let i=0;timers.length&&i<10;i++)timers.shift()();assert(!playing);assert.equal(Object.keys(jobs).length,0);
console.log('PASS: player-state fallback, one cache retry, retry exhaustion advances queue, buffer gate, stop while buffering');

// New commands; finish deferred timer setup from previous test.
deferTimers=false; initialReady=true;
run('p','seek fixture'); let seekId=new URL(track.url()).searchParams.get('id'); let downloads=prepared.length;
run('v','37');assert.equal(volume,37);run('v','101');assert.equal(volume,37);run('v');assert(messages.at(-1)[1].includes('37%'));
run('seek','1:10');assert(track.url().includes('pos=70'));assert.equal(prepared.length,downloads);let seekURL=track.url();
run('seek','9:99');assert.equal(track.url(),seekURL);run('seek','100');assert.equal(track.url(),seekURL);
run('pause');run('seek','0:20');assert(!playing);run('resume');assert(track.url().includes('pos=20'));assert.equal(prepared.length,downloads);
run('p','queued next');run('loop','on');jobs[seekId].state='done';let oldTrack=track;now+=81000;playing=false;fire('trackEnd',oldTrack);assert(playing);assert(track.url().includes('pos=0'));assert.equal(prepared.length,downloads);assert.equal(new URL(track.url()).searchParams.get('id'),seekId);
fire('trackEnd',oldTrack);assert.equal(prepared.length,downloads);run('loop','off');now+=101000;playing=false;fire('trackEnd',track);assert(playing);assert.equal(prepared.length,downloads+1);run('stop');assert(!playing);
run('p','early end');let earlyId=new URL(track.url()).searchParams.get('id');run('loop','on');jobs[earlyId].state='done';run('p','next after early end');playing=false;fire('trackEnd',track);assert.notEqual(new URL(track.url()).searchParams.get('id'),earlyId);run('stop');
run('p','not buffered');let bufferingId=new URL(track.url()).searchParams.get('id');jobs[bufferingId].bytes=200000;let original=track.url();run('seek','50');assert.equal(track.url(),original);run('stop');
console.log('PASS: volume range/query, cached seek, paused seek, invalid/unbuffered seek, repeat cached job, stale event, loop off, premature end advances queue');
const sp='https://open.spotify.com/track/3n3Ppam7vgaVa1iaRUc9Lp?si=fixture';
run('p',sp);assert.equal(prepared.at(-1),sp);let spotifyJob=new URL(track.url()).searchParams.get('id');jobs[spotifyJob].meta.spotify_title='Mr. Brightside';jobs[spotifyJob].meta.spotify_artist='The Killers';jobs[spotifyJob].meta.spotify_url=sp.split('?')[0];intervals[0]();run('np');assert(messages.at(-1)[1].includes('Requested via Spotify'));assert(messages.at(-1)[1].includes('Mr. Brightside'));let oldStream=track.url();now+=3000;fire('chat',{client,mode:2,channel,text:'[URL]'+sp+'[/URL]'});assert.equal(track.url(),oldStream);run('q');assert(messages.at(-1)[1].includes('spotify.com'));let n=prepared.length;run('p','https://open.spotify.com/playlist/3n3Ppam7vgaVa1iaRUc9Lp');assert(messages.at(-1)[1].includes('not supported'));assert.equal(prepared.length,n);run('stop');console.log('PASS: Spotify track command, auto-link queues without interrupting, requested metadata, playlist rejection');
const tg='https://t.me/channelname/123';run('p',tg);assert.equal(prepared.at(-1),tg);let tgId=new URL(track.url()).searchParams.get('id');jobs[tgId].meta={title:'Telegram fixture',duration:1300,source:'Telegram'};jobs[tgId].bytes=1300*16000;jobs[tgId].state='done';intervals[0]();run('seek','1200');assert(track.url().includes('pos=1200'));run('pause');run('resume');let afterPause=Number(new URL(track.url()).searchParams.get('pos'));assert(afterPause>=1200&&afterPause<1210);let saved=track.url();run('seek','1800');assert.equal(track.url(),saved);now+=3000;fire('chat',{client,mode:2,channel,text:'[URL]'+tg+'[/URL]'});run('q');assert(messages.at(-1)[1].includes('t.me'));run('stop');let tgCount=prepared.length;run('p','https://t.me/c/123/456');assert.equal(prepared.length,tgCount);console.log('PASS: Telegram explicit and auto URL, long-track seek, pause/resume, private URL rejection');

for(const [cmd,prefix] of [['ps','scsearch1:'],['py','ytsearch1:'],['pym','ytmsearch:'],['add','autosearch:']]){run(cmd,'music name');assert.equal(prepared.at(-1),prefix+'music name');run('stop');} let count=prepared.length;run('ps','https://soundcloud.com/a/b');assert.equal(prepared.length,count);console.log('PASS: independent search commands and default add, no URLs in explicit search');

run('stop');let apple='https://music.apple.com/us/album/fixture/1440903339?i=1440903439';run('p',apple);assert.equal(prepared.at(-1),apple);run('stop');let appleCount=prepared.length;run('p','https://music.apple.com/us/album/fixture/1440903339');assert.equal(prepared.length,appleCount);console.log('PASS: Apple track URL accepted; album without track ID rejected');
run('pd','Fixture Artist Fixture Song');assert.equal(prepared.at(-1),'dzsearch:Fixture Artist Fixture Song');run('stop');run('pt','Fixture Artist Fixture Song');assert.equal(prepared.at(-1),'tgsearch:Fixture Artist Fixture Song');run('stop');console.log('PASS: independent Deezer and Telegram commands');
