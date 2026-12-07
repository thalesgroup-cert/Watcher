import { useQuery } from '@tanstack/react-query';
import { useProfile, useUpdateProfile } from '../auth/hooks';
import { fetchSetupProgress } from '../timeline/api';

interface StoredOnboarding {
    dismissed?: boolean;
    tours_seen?: string[];
    /** Steps of the setup guide already done: kept, so that clearing the activity journal does not tick them off again. */
    done?: string[];
}

/** Setup guide and page tours of the signed-in user, kept in the profile so they follow the account across browsers. */
export function useOnboarding() {
    const { data: profile } = useProfile();
    const update = useUpdateProfile();
    const stored = (profile?.preferences?.onboarding ?? {}) as StoredOnboarding;
    const dismissed = !!stored.dismissed;
    const toursSeen = stored.tours_seen ?? [];
    const doneSteps = stored.done ?? [];

    const save = (next: StoredOnboarding) => {
        if (!profile) return;
        update.mutate({ preferences: { ...profile.preferences, onboarding: { dismissed, tours_seen: toursSeen, done: doneSteps, ...next } } });
    };

    return {
        /** False until the profile has loaded, so the guide does not flash for people who already hid it. */
        ready: !!profile,
        dismissed,
        toursSeen,
        doneSteps,
        setDismissed: (value: boolean) => save({ dismissed: value }),
        markTourSeen: (id: string) => {
            if (!toursSeen.includes(id)) save({ tours_seen: [...toursSeen, id] });
        },
        rememberSteps: (ids: string[]) => save({ done: [...new Set([...doneSteps, ...ids])] }),
    };
}

/** What this person created, from the activity journal: the setup guide is theirs, not the one of the whole instance. */
export function useSetupProgress(enabled: boolean) {
    // Asked again every time the page is shown: what was just added must tick the step at once
    return useQuery({ queryKey: ['setup-progress'], queryFn: fetchSetupProgress, enabled, staleTime: 0, refetchOnMount: 'always' });
}
