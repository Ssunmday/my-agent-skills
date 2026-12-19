function buildNameplateTimeline(total) {
 const baseEntry=0.28,baseExit=0.22;
 const tl=gsap.timeline({paused:true});
 // Native clip start/duration are the only timing inputs. Change live occurrences, not this motion implementation.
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
  tl.fromTo(motion,{x:-22,y:8,scale:.94,opacity:0},{x:0,y:0,scale:1,opacity:1,duration:entry,ease:'back.out(1.4)',immediateRender:false},start);
 const kicker=plate.querySelector('.np-kicker');if(kicker)tl.fromTo(kicker,{y:5,opacity:0},{y:0,opacity:1,duration:.13*motionScale,ease:'power2.out',immediateRender:false},start+.11*motionScale);
  tl.to(motion,{opacity:0,y:-9,duration:exit,ease:'power1.in'},out);
 }
 tl.to({},{duration:total},0);
 return tl;
}
