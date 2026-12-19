function buildNameplateTimeline(total) {
 const baseEntry=.94,baseExit=.36;
 const tl=gsap.timeline({paused:true});
 // Current copy, anchors and native clip intervals are the edit inputs. Keep the finite ribbon/fleck motion for ordinary adaptation.
 for(const plate of document.querySelectorAll('.np[data-nameplate-bound="true"]')){
  const start=Number(plate.dataset.start),span=Number(plate.dataset.duration);
  if(!plate.id||!Number.isFinite(start)||!Number.isFinite(span)||start<0||span<=0||start+span>total+.001)throw Error('Invalid nameplate ID or interval');
  const motion=plate.querySelector('.np-motion'),name=plate.querySelector('.np-name');
  const role=plate.dataset.roleEnabled==='true'?plate.querySelector('.np-role:not([hidden])'):null;
  // Preserve reading time before allocating the style's entry and exit.
  const readingMinimum=Math.min(role?1.2:1,span*.8);
  const motionScale=Math.min(1,(span-readingMinimum)/(baseEntry+baseExit));
  const entry=baseEntry*motionScale,exit=baseExit*motionScale;
  const out=start+span-exit;
  const count=Array.from(name.textContent.trim()).length;
  const fontSize=Math.min(154,Math.floor((374-6*count)/Math.max(1,count)));
  name.style.fontSize=fontSize+'px';
  const typeBottom=40+fontSize*1.10;
  if(role)role.style.top=typeBottom+14+'px';
  tl.fromTo(motion,{opacity:0,scale:.99},{opacity:1,scale:1,duration:.14*motionScale,ease:'power1.out',immediateRender:false},start);
  tl.fromTo(name,{opacity:0,clipPath:'inset(0% 100% 0% 0%)'},{opacity:1,clipPath:'inset(0% 0% 0% 0%)',duration:entry*.78,ease:'power1.inOut',immediateRender:false},start+entry*.14);
  const strokes=[plate.querySelector('.np-back-stroke'),plate.querySelector('.np-front-stroke'),plate.querySelector('.np-front-highlight')];
  strokes.forEach((stroke,j)=>{
   const delay=j===0?0:entry*.12,run=entry*.66;
   tl.fromTo(stroke,{attr:{'stroke-dashoffset':1.08},opacity:0},{attr:{'stroke-dashoffset':-.20},opacity:j===2?.72:.90,duration:run,ease:'power1.inOut',immediateRender:false},start+delay);
   tl.to(stroke,{attr:{'stroke-dashoffset':-.42},opacity:0,duration:entry-delay-run,ease:'power1.in'},start+delay+run);
  });
  if(role)tl.fromTo(role,{opacity:0,y:5},{opacity:1,y:0,duration:entry*.18,ease:'power1.out',immediateRender:false},start+entry*.82);
  const flecks=plate.querySelectorAll('.np-flecks i');
  flecks.forEach((dot,j)=>{
   const a=(j*137.508+17)*Math.PI/180,u=((j*23+3)%89)/88;
   const x=215+Math.cos(a)*181,y=146+Math.sin(a)*86;
   const delay=entry*(.12+u*.35),landed=Math.min(start+delay+entry*.30,out-.02*motionScale);
   tl.fromTo(dot,{x:215+Math.cos(a-.55)*166,y:146+Math.sin(a-.55)*73,rotation:((j*31)%90)-45,opacity:0,scale:.35},{x,y,rotation:((j*47)%120)-60,opacity:.45+u*.4,scale:.65+u*.7,duration:landed-start-delay,ease:'power1.out',immediateRender:false},start+delay);
   tl.to(dot,{x:x+Math.cos(a)*22,y:y+Math.sin(a)*17+10,opacity:0,scale:.12,duration:Math.min(.38*motionScale,out-landed),ease:'power1.in'},landed);
   if(j<10&&span-entry-exit>.85){
    tl.fromTo(dot,{x:35+u*360,y:Math.min(typeBottom,230),opacity:.6,scale:.7},{x:43+u*360,y:Math.min(typeBottom,230)+18,opacity:0,scale:.15,duration:exit,ease:'power1.out',immediateRender:false},out);
   }
  });
  // The ribbon signature ends at entrance completion. Complete lettering and anchor stay still while read.
  tl.to(name,{opacity:0,clipPath:'inset(0% 0% 0% 100%)',duration:exit,ease:'power1.in'},out);
  tl.to(motion,{opacity:0,duration:exit,ease:'power1.in'},out);
 }
 tl.to({},{duration:total},0);
 return tl;
}
