namespace Catalog.Domain.Primitives;

/// <summary>
/// Marker interface implemented by all Domain Events.
/// MediatR dispatches events through this interface.
/// </summary>
public interface IDomainEvent;
