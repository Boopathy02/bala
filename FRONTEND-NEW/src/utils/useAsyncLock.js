import { useCallback, useRef } from "react";

const useAsyncLock = () => {
  const lockRef = useRef(false);

  const runLocked = useCallback(async (fn) => {
    if (lockRef.current) {
      return;
    }
    lockRef.current = true;
    try {
      return await fn();
    } finally {
      lockRef.current = false;
    }
  }, []);

  return runLocked;
};

export default useAsyncLock;
