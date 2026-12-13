import {useEffect,useRef,useState} from 'react';

type Point=[number,number];
type Props={waveform:Point[];peaks:number[];startMs:number;durationMs:number;zoom:number;offset:number;range:number};

export function ReviewWaveform({waveform,peaks,startMs,durationMs,zoom,offset,range}:Props){
  const canvas=useRef<HTMLCanvasElement>(null);
  const [cursor,setCursor]=useState<{time:number;value:number}|null>(null);
  const widthMs=Math.min(zoom*1000,Math.max(durationMs,200));
  useEffect(()=>{
    const node=canvas.current!;
    const context=node.getContext('2d')!;
    const draw=()=>{
      const {width,height}=node.getBoundingClientRect();
      const ratio=devicePixelRatio||1;
      node.width=width*ratio;node.height=height*ratio;
      context.scale(ratio,ratio);
      const palette=getComputedStyle(node);
      const left=55,right=width-13,top=16,bottom=height-28;
      if(right<=left||bottom<=top||!waveform.length)return;
      const visible=waveform.filter(([time])=>time>=offset&&time<=offset+widthMs);
      const values=waveform.map(point=>point[1]);
      const min=Math.min(...values),max=Math.max(...values);
      const center=(min+max)/2,half=range||Math.max((max-min)*.59,10);
      const x=(time:number)=>left+(time-offset)/widthMs*(right-left);
      const y=(value:number)=>bottom-(value-center+half)/(2*half)*(bottom-top);
      context.font='11px ui-monospace, monospace';
      const grid=(fromX:number,fromY:number,toX:number,toY:number,strong:boolean)=>{
        context.strokeStyle=palette.getPropertyValue(strong?'--review-grid-major':'--review-grid');
        context.lineWidth=1;
        context.beginPath();context.moveTo(fromX,fromY);context.lineTo(toX,toY);context.stroke();
      };
      const firstTick=Math.ceil((startMs+offset)/200);
      for(let tick=firstTick;tick*200<=startMs+offset+widthMs;tick++){
        const pos=x(tick*200-startMs), major=tick%5===0;
        grid(pos,top,pos,bottom,major);
        if(major&&(width>450||tick%10===0)){
          context.fillStyle=palette.getPropertyValue('--muted');
          context.textAlign='center';context.fillText(`${tick/5}s`,pos,bottom+17);
        }
      }
      for(let row=0;row<=10;row++){
        const value=center+half*(1-row/5),pos=y(value);
        grid(left,pos,right,pos,row%5===0);
        if(row%5===0){
          context.fillStyle=palette.getPropertyValue('--muted');
          context.textAlign='right';context.fillText(value.toFixed(0),left-7,pos+4);
        }
      }
      context.save();
      context.beginPath();context.rect(left,top,right-left,bottom-top);context.clip();
      context.strokeStyle=palette.getPropertyValue('--review-trace');context.lineWidth=1.45;
      context.beginPath();
      visible.forEach(([time,value],index)=>{
        if(index===0)context.moveTo(x(time),y(value));
        else context.lineTo(x(time),y(value));
      });
      context.stroke();
      context.fillStyle=palette.getPropertyValue('--review-flag');
      for(const index of peaks){
        const point=waveform[index];
        if(!point||point[0]<offset||point[0]>offset+widthMs)continue;
        const pos=x(point[0]),mark=Math.max(top+3,y(point[1])-10);
        context.beginPath();context.moveTo(pos-3.5,mark);context.lineTo(pos+3.5,mark);context.lineTo(pos,mark+6);
        context.fill();
      }
      if(cursor&&cursor.time>=offset&&cursor.time<=offset+widthMs){
        const pos=x(cursor.time);
        context.setLineDash([4,4]);
        grid(pos,top,pos,bottom,true);
        context.setLineDash([]);
        context.fillStyle=palette.getPropertyValue('--review-trace');
        context.beginPath();context.arc(pos,y(cursor.value),3,0,Math.PI*2);context.fill();
      }
      context.restore();
    };
    const resize=new ResizeObserver(draw);
    const theme=new MutationObserver(draw);
    resize.observe(node);
    theme.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
    draw();
    return()=>{resize.disconnect();theme.disconnect();};
  },[waveform,peaks,startMs,widthMs,offset,range,cursor]);
  return <div className="review-plot">
    <canvas ref={canvas} role="img" aria-label="ECG waveform in ADC counts plotted against elapsed seconds"
      onPointerLeave={()=>setCursor(null)} onPointerMove={event=>{
        const rect=event.currentTarget.getBoundingClientRect();
        const fraction=(event.clientX-rect.left-55)/(rect.width-68);
        if(fraction<0||fraction>1||!waveform.length){setCursor(null);return;}
        const target=offset+fraction*widthMs;
        const [time,value]=waveform.reduce((nearest,point)=>Math.abs(point[0]-target)<Math.abs(nearest[0]-target)?point:nearest);
        setCursor({time,value});
      }}/>
    {cursor&&<output className="review-plot-readout">{((startMs+cursor.time)/1000).toFixed(3)} s · {cursor.value.toFixed(1)} counts</output>}
  </div>;
}
