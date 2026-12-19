(() => {
  const root=document.getElementById('root'), picture=document.getElementById('tail-frame');
  let appliedSource=null;
  const validate=props=>{
    if (!Number.isInteger(props.width) || !Number.isInteger(props.height) || props.duration-props.flashDuration<=1/30) {
      throw new Error('Ending timing and dimensions must fit the render grid');
    }
  };
  window.__MG_READY__=MG.initialize({
    validate,
    async prepare(props){
      const current=picture.getAttribute('src');
      const fallback=document.getElementById('image-default').dataset.source;
      if (current && appliedSource===null && props.imageSrc===fallback) { await picture.decode(); return; }
      if (current && new URL(current,document.baseURI).href===new URL(props.imageSrc,document.baseURI).href) { await picture.decode(); return; }
      const photo=new Image();
      photo.crossOrigin='anonymous';
      photo.src=props.imageSrc;
      await photo.decode();
    },
    async apply(props){
      const fallback=document.getElementById('image-default').dataset.source;
      const current=picture.getAttribute('src');
      const localizedDefault=current && appliedSource===null && props.imageSrc===fallback;
      if (!localizedDefault && (!current || new URL(current,document.baseURI).href!==new URL(props.imageSrc,document.baseURI).href)) {
        picture.crossOrigin='anonymous';
        picture.src=props.imageSrc;
        await picture.decode();
      }
      appliedSource=props.imageSrc;
      const {width,height,duration}=props;
      Object.assign(root.dataset,{width,height,duration});
      for (const element of [document.documentElement,document.body,root]) {
        element.style.setProperty('width',width+'px','important');
        element.style.setProperty('height',height+'px','important');
      }
      document.getElementById('graphics').dataset.duration=duration;
    }
  }, props=>{
    const {duration,flashDuration,zoomEnd}=props;
    const timeline=gsap.timeline({paused:true});
    timeline.fromTo('#flash',{opacity:1},{opacity:0,duration:flashDuration,ease:'none'},0);
    timeline.fromTo(picture,{scale:1},{scale:zoomEnd,duration:duration-flashDuration-1/30,ease:'sine.inOut',immediateRender:false},flashDuration);
    timeline.to({},{duration},0);
    window.__timelines=window.__timelines||{};
    window.__timelines[root.dataset.compositionId]=timeline;
    return {timeline};
  });
})();
