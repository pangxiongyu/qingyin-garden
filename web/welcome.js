const page = document.querySelector("#welcome");
const scene = page.querySelector(".scene");
const canFollow = matchMedia("(any-hover: hover) and (any-pointer: fine) and (prefers-reduced-motion: no-preference)");

let frame = 0;
let targetX = 0;
let targetY = 0;
let x = 0;
let y = 0;

function paint() {
  frame = 0;
  x += (targetX - x) * .1;
  y += (targetY - y) * .1;

  const moving = Math.abs(targetX - x) + Math.abs(targetY - y) > .5;
  scene.style.setProperty("--x", (moving ? x : targetX) + "px");
  scene.style.setProperty("--y", (moving ? y : targetY) + "px");
  if (moving) frame = requestAnimationFrame(paint);
}

function follow(event) {
  if (!canFollow.matches || event.pointerType === "touch") return;

  const bounds = page.getBoundingClientRect();
  targetX = event.clientX - bounds.left;
  targetY = event.clientY - bounds.top;

  if (!scene.hasAttribute("data-lit")) {
    x = targetX;
    y = targetY;
    scene.setAttribute("data-lit", "");
    paint();
  } else if (!frame) {
    frame = requestAnimationFrame(paint);
  }
}

function stop() {
  cancelAnimationFrame(frame);
  frame = 0;
  scene.removeAttribute("data-lit");
}

page.addEventListener("pointermove", follow, { passive: true });
page.addEventListener("pointerleave", stop);
window.addEventListener("blur", stop);
canFollow.addEventListener("change", stop);
