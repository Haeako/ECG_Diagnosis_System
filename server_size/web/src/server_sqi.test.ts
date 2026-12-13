import {describe,it,expect} from 'vitest';
import {serverSQIPresentation,emptyState,ECGStore,type ServerSQI} from './model';

describe('server template SQI presentation',()=>{
  it('waits for a complete server window and reports offline/stale states',()=>{
    expect(serverSQIPresentation(null,null,true).value).toBe('Waiting');
    expect(serverSQIPresentation(null,null,false).value).toBe('Offline');
    expect(serverSQIPresentation({status:'processing',method:'orphanidou2015_charlton_template',features:null},0,true).value).toBe('Processing');
    const good:ServerSQI={status:'ok',method:'orphanidou2015_charlton_template',features:null,quality_label:'acceptable'};
    expect(serverSQIPresentation(good,30,true).value).toBe('Stale');
  });
  it('renders binary quality without turning model outputs into a percentage',()=>{
    const result:ServerSQI={status:'ok',method:'orphanidou2015_charlton_template',features:null,quality_label:'acceptable'};
    expect(serverSQIPresentation(result,1,true).value).toBe('Usable');
    expect(serverSQIPresentation({...result,quality_label:'unacceptable'},1,true).value).toBe('Unusable');
    const store=new ECGStore();store.ingest({...emptyState(),server_sqi:result});
    expect(store.state.server_sqi?.quality_label).toBe('acceptable');
    expect(serverSQIPresentation({status:'unavailable',method:result.method,features:null,reason:'GPU unavailable'},0,true).detail).toBe('GPU unavailable');
  });
});
