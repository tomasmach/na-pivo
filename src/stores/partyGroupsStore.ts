import AsyncStorage from '@react-native-async-storage/async-storage';
import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';

export interface PartyGroup {
  id: string;
  name: string;
  memberIds: string[];
  updatedAt: string;
}

interface PartyGroupsState {
  groups: PartyGroup[];
}

export const usePartyGroupsStore = create<PartyGroupsState>()(
  persist(
    (): PartyGroupsState => ({
      groups: [],
    }),
    {
      name: 'na-pivo-party-groups',
      storage: createJSONStorage(() => AsyncStorage),
      partialize: (state) => ({
        groups: state.groups,
      }),
    },
  ),
);
