export class LatestGate {
  private current = 0;

  start(): number {
    this.current += 1;
    return this.current;
  }

  isCurrent(token: number): boolean {
    return token === this.current;
  }

  cancel(): void {
    this.current += 1;
  }
}

export class IdempotencyKeeper {
  private signature: string | null = null;
  private key: string | null = null;
  private generator: () => string;

  constructor(generator: () => string) {
    this.generator = generator;
  }

  keyFor(signature: string): string {
    if (this.signature !== signature || !this.key) {
      this.signature = signature;
      this.key = this.generator();
    }
    return this.key;
  }

  reset(): void {
    this.signature = null;
    this.key = null;
  }
}
