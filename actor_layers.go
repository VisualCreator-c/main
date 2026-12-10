package main

var defaultActorOrder = [actorCount]int{petActor, treeActor, giftActor, giftActor + 1, giftActor + 2}
var actorNames = [actorCount]string{"Снеговик", "Ёлка", "Подарок 1", "Подарок 2", "Подарок 3"}

func normalizeActorOrder(order [actorCount]int) [actorCount]int {
	var seen [actorCount]bool
	for _, n := range order {
		if n < 0 || n >= actorCount || seen[n] {
			return defaultActorOrder
		}
		seen[n] = true
	}
	return order
}

func (s settings) actorEnabled(i int) bool {
	if !s.Decorations || i < 0 || i >= actorCount {
		return false
	}
	switch i {
	case petActor:
		return s.Snowman
	case treeActor:
		return s.Tree
	default:
		return s.Gifts
	}
}

func (s *settings) bringForward(i int) bool {
	if !s.actorEnabled(i) {
		return false
	}
	for k, actor := range s.ActorOrder {
		if actor != i {
			continue
		}
		if k == actorCount-1 {
			return false
		}
		copy(s.ActorOrder[k:], s.ActorOrder[k+1:])
		s.ActorOrder[actorCount-1] = i
		return true
	}
	return false
}

func (s settings) frontActor() int {
	for k := actorCount - 1; k >= 0; k-- {
		if i := s.ActorOrder[k]; s.actorEnabled(i) {
			return i
		}
	}
	return -1
}
