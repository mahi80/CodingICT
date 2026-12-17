/* SYNTHETIC DEMO DATA - not a real patient */
libname clin '/data/clinical';
proc format;
  value $dxgrp 'E11.9'='Type 2 diabetes' 'I10'='Hypertension' 'J20.9'='Acute bronchitis' other='Other';
run;
%macro flag(x); %mend;
data clin.coded; set clin.notes;
  if index(lowcase(note),'diabet') then dx='E11.9';
  else if index(lowcase(note),'hypertens') then dx='I10';
run;
