import {useEffect,useRef} from 'react'
export function usePolling(callback:()=>Promise<unknown>,enabled=true){
 const latest=useRef(callback);latest.current=callback
 useEffect(()=>{if(!enabled)return;let cancelled=false;let timer:ReturnType<typeof setTimeout>
 const run=async()=>{if(!document.hidden)try{await latest.current()}catch{}if(!cancelled)timer=setTimeout(run,2000)}
 const visible=()=>{if(!document.hidden){clearTimeout(timer);void run()}}
 timer=setTimeout(run,2000);document.addEventListener('visibilitychange',visible)
 return()=>{cancelled=true;clearTimeout(timer);document.removeEventListener('visibilitychange',visible)}
 },[enabled])
}
