import {describe,it,expect} from 'vitest';
import {canSync} from './Recordings';
import {emptyState} from './model';

describe('SD sync availability',()=>{
  it('requires connected, idle gateway and no transfer',()=>{
    const idle={...emptyState(),connection:'connected'};
    expect(canSync(idle,false)).toBe(true);
    for(const state of [{...idle,streaming:true},{...idle,session_id:'recording'},{...idle,sync_busy:true},emptyState()]){
      expect(canSync(state,false)).toBe(false);
    }
    expect(canSync(idle,true)).toBe(false);
  });
});
