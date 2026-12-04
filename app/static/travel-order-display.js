'use strict';
// Display legacy slash-separated issued references in the same format as new filings.
function formatTravelOrderNumber(value){
 const text=String(value??'');
 return text.replace(/^RO\s*1\s+([0-9]{4})[-/]([0-9]{1,2})[-/]([0-9]+)$/i,(_,year,month,sequence)=>'RO 1 '+year+'-'+month.padStart(2,'0')+'-'+sequence);
}
