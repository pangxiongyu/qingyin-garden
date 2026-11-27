const page = document.querySelector("#welcome");
const scene = page.querySelector(".scene");
const canFollow = matchMedia("(any-hover: hover) and (prefers-reduced-motion: no-preference)");
let frame=0, targetX=0, targetY=0, x=0, y=0;
function move() {
  frame=0;
  x+=(targetX-x)*.11;
  y+=(targetY-y)*.11;
  scene.style.setProperty("--x",x+"px");
  scene.style.setProperty("--y",y+"px");
  if(Math.abs(targetX-x)+Math.abs(targetY-y)>.5) frame=requestAnimationFrame(move);
}
page.addEventListener("pointermove",event=>{
  if(!canFollow.matches||event.pointerType==="touch") return;
  const bounds=page.getBoundingClientRect();
  targetX=event.clientX-bounds.left;targetY=event.clientY-bounds.top;
  if(!scene.hasAttribute("data-lit")) { x=targetX;y=targetY;scene.setAttribute("data-lit",""); }
  if(!frame) frame=requestAnimationFrame(move);
},{passive:true});
function stop() { if(frame) cancelAnimationFrame(frame);frame=0;scene.removeAttribute("data-lit"); }
page.addEventListener("pointerleave",stop);window.addEventListener("blur",stop);canFollow.addEventListener("change",stop);
