function buildNameplateTimeline(total) {
 const baseEntry=0.82,baseExit=0.36;
 const tl=gsap.timeline({paused:true});
 const matrix=(offset)=>`1 0 0 0 0 0 1 0 0 0 0 0 1 0 0 8 0 0 0 ${offset}`;
 // Native clip intervals are the adaptation inputs. This deterministic glyph/dust motion stays unchanged for ordinary edits.
 for(const plate of document.querySelectorAll('.np[data-nameplate-bound="true"]')){
  const start=Number(plate.dataset.start),span=Number(plate.dataset.duration);
  if(!plate.id||!Number.isFinite(start)||!Number.isFinite(span)||start<0||span<=0||start+span>total+.001)throw Error('Invalid nameplate ID or interval');
  const motion=plate.querySelector('.np-motion'),name=plate.querySelector('.np-name');
  const filter=plate.querySelector('filter'),gate=plate.querySelector('feColorMatrix');
  const role=plate.dataset.roleEnabled==='true'?plate.querySelector('.np-role:not([hidden])'):null;
  // Preserve reading time before allocating the style's entry and exit.
  const readingMinimum=Math.min(role?1.2:1,span*.8);
  const motionScale=Math.min(1,(span-readingMinimum)/(baseEntry+baseExit));
  const entry=baseEntry*motionScale,exit=baseExit*motionScale;
  const out=start+span-exit;
  const filterId='name-reveal-'+plate.id;
  filter.id=filterId;name.style.filter='url(#'+filterId+')';
  name.dataset.glint=name.textContent.trim();
  const fontSize=Number.parseFloat(getComputedStyle(name).fontSize);
  const count=Array.from(name.textContent.trim()).length;
  const height=count*(fontSize+12);
  name.style.height=height+'px';
  if(role)role.style.top=Math.min(height*.45,190)+'px';
  tl.fromTo(motion,{opacity:0,y:6},{opacity:1,y:0,duration:.16*motionScale,ease:'power1.out',immediateRender:false},start);
  tl.fromTo(name,{opacity:0,clipPath:'inset(0% 0% 94% 0%)'},{opacity:1,clipPath:'inset(0% 0% 0% 0%)',duration:entry,ease:'power1.out',immediateRender:false},start);
  tl.fromTo(gate,{attr:{values:matrix(-6)}},{attr:{values:matrix(1)},duration:entry-.04*motionScale,ease:'power1.out',immediateRender:false},start+.02*motionScale);
  if(role)tl.fromTo(role,{opacity:0,y:8},{opacity:1,y:0,duration:entry*.45,ease:'power1.out',immediateRender:false},start+entry*.45);
  // Existing decorative nodes use fixed index formulas, never random generation or playback clocks.
  const dots=plate.querySelectorAll('.np-dust i');
  dots.forEach((dot,j)=>{
   const u=((j*37+11)%101)/100,v=((j*29+7)%97)/96;
   const delay=((j*13)%19)/19*entry*.34;
   const x=18+u*202,y=8+v*Math.min(height+62,744);
   const landed=Math.min(start+delay+entry*.72,out-.02*motionScale);
   const travel=landed-start-delay,tail=Math.min(.52*motionScale,out-landed);
   tl.fromTo(dot,{x:88+u*84,y:Math.min(height+25+v*45,790),opacity:0,scale:.25},{x,y,opacity:.42+u*.4,scale:.65+v*.6,duration:travel,ease:'power2.out',immediateRender:false},start+delay);
   tl.to(dot,{x:x+(u-.5)*36,y:y+20+v*20,opacity:0,scale:.18,duration:tail,ease:'power1.in'},landed);
  });
  // One highlight pass; keep the lettering and its anchor still during the reading hold.
  const shineStart=start+entry+.18,shineEnd=Math.min(shineStart+.96,out-.04);
  if(shineEnd>shineStart+.25){
   tl.fromTo(name,{'--sheen':135,'--glint-opacity':0},{'--sheen':-15,'--glint-opacity':1,duration:shineEnd-shineStart-.20,ease:'power1.inOut',immediateRender:false},shineStart);
   tl.to(name,{'--glint-opacity':0,duration:.20},shineEnd-.20);
  }
  tl.fromTo(gate,{attr:{values:matrix(1)}},{attr:{values:matrix(-6)},duration:exit,ease:'power1.in',immediateRender:false},out);
  tl.to(motion,{opacity:0,duration:exit,ease:'power1.in'},out);
 }
 tl.to({},{duration:total},0);
 return tl;
}
