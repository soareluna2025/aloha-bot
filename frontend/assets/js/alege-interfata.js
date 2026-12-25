// The home screen icon opens "/": it goes straight to the new interface. "/?veche" keeps the old one,
// reachable from Setări. replace() leaves no entry behind, so the back gesture cannot bounce.
if (!/[?&]veche\b/.test(location.search)) location.replace("/assets/nou/index.html" + location.hash);
