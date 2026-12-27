const { chromium } = require("@playwright/test");
const assert = require("node:assert/strict");
const port = Number(process.argv[2]);
assert.ok(Number.isInteger(port) && port > 0 && port < 65536, "Укажите порт локального Next.js");
const uuid = n => `30000000-0000-4000-8000-${String(n).padStart(12,"0")}`;
const author = {userId:uuid(20000),displayName:"Пешеход"};
const createdAt = "2026-06-14T06:42:00Z";
const post = {id:uuid(30000),text:"Путь до реки",author,publishedAt:createdAt,community:null};
const data = Array.from({length:11000},(_,i)=>({
  depth:i%11===0?0:1,hasReplies:i%11===0,canReply:true,status:"Active",
  id:uuid(i),parentId:i%11===0?null:uuid(i-i%11),text:"Комментарий о прогулке "+i,createdAt,author
}));
const roots = data.filter(item=>item.parentId===null);
const json = JSON.stringify({items:roots.slice(0,20),nextCursor:"20"});
const median = values => Math.round(values.sort((a,b)=>a-b)[Math.floor(values.length/2)]);
async function run(){
  const browser = await chromium.launch();
  try{
    const page = await browser.newPage({viewport:{width:1280,height:720}});
    const url = "http://127.0.0.1:" + port + "/posts/" + post.id;
    let reads = 0, writes = 0;
    await page.route("**/api/identity/session",r=>r.fulfill({json:author}));
    await page.route("**/api/posts/"+post.id,r=>r.fulfill({json:post}));
    await page.route("**/api/posts/"+post.id+"/comments/page",r=>{
      reads++;
      return r.fulfill({body:json,contentType:"application/json"});
    });
    await page.route("**/api/posts/"+post.id+"/comments",r=>{
      assert.equal(r.request().method(),"POST");
      const body=r.request().postDataJSON();
      const saved = {...body,id:uuid(11000+writes++),createdAt:"2026-06-14T07:42:00Z",author,
        depth:body.parentId?1:0,hasReplies:false,canReply:true,status:"Active"};
      return r.fulfill({status:201,json:saved});
    });
    // Первое открытие прогревает сервер. Для пяти следующих точка отсчёта — начало навигации.
    const opens = [], keys = [];
    for(let i=0;i<6;i++){
      await page.goto(url,{waitUntil:"domcontentloaded"});
      await page.waitForFunction(()=>document.querySelector(".comments li") && document.querySelector("textarea"));
      const t = await page.evaluate(()=>performance.now());
      if(i) opens.push(t);
    }
    const rows = await page.locator(".comments li[id]").count();
    const dom = await page.locator("*").count();
    const scriptBytes = await page.evaluate(()=>performance.getEntriesByType("resource").filter(e=>e.name.includes(".js")).reduce((n,e)=>n+e.decodedBodySize,0));
    const input = page.locator("textarea");
    await input.focus();
    for(const letter of "abc"){
      await page.evaluate(()=>document.addEventListener("input",()=>{window.start=performance.now()}, {once:true}));
      await page.keyboard.press(letter);
      keys.push(await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>resolve(performance.now()-window.start)))));
    }
    const initial=reads;
    async function send(i){
      return page.evaluate(async id=>{
        const start=performance.now();
        document.querySelector("textarea").form.requestSubmit();
        // Отправка завершается в кадре с фокусом на добавленной сервером записи.
        return new Promise((resolve,reject)=>{
          function check(){
            if(document.activeElement.id==="comment-"+id) return resolve(performance.now()-start);
            if(performance.now()-start>5000) return reject(new Error("Нет фокуса после отправки"));
            requestAnimationFrame(check);
          }
          requestAnimationFrame(check);
        });
      },uuid(11000+i));
    }
    const comment=await send(0);
    await page.locator("#comment-"+uuid(0)).waitFor();
    const choose=await page.evaluate(async id=>{
      const start=performance.now();
      document.querySelector("#comment-"+id+" .comment-actions button").click();
      return new Promise(resolve=>requestAnimationFrame(()=>resolve(performance.now()-start)));
    },uuid(0));
    await input.fill("Тестовый ответ");
    const reply=await send(1);
    assert.equal(writes,2);
    assert.equal(reads,initial);
    assert.equal(rows,20);
    console.log(JSON.stringify({
      version: browser.version(), open: median(opens), input: median(keys), choose: Math.round(choose),
      comment: Math.round(comment), reply: Math.round(reply), rows, dom, js: scriptBytes,
      pageBytes: Buffer.byteLength(json), writes, reads: reads - initial,
    }));
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1});
